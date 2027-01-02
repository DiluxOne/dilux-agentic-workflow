#!/usr/bin/env python3
"""Break DAW on purpose, one fault at a time, and see whether the suite notices.

A test suite that always passes and a test suite that cannot fail look exactly
alike from the outside. The only way to tell them apart is to introduce a defect
you know is real and check that something goes red. That is all this is.

Each mutation below describes a defect class this design is built to prevent —
not a hypothetical, but a way these guards are known to fail. If a mutation survives, the suite has a blind spot at
exactly that spot — and the fix is a new check, not a smaller mutation list.

    python3 scripts/mutate.py            # run them all, print the kill rate
    python3 scripts/mutate.py --list     # just show what would run
    python3 scripts/mutate.py --only 3 7 # run a subset while iterating

Exit 0 when every mutation is killed. Exit 1 when any survives: a surviving
mutation is a hole, and the number is the project's real coverage figure.

A fault is judged by what is known to catch it, a test or a check named by its
line in `scripts/catchers.d/` (#233), and by the whole suite when that says
nothing or there is no line yet:

    python3 scripts/mutate.py --write-catchers --issue 233 --only 3  # find it, write it
    python3 scripts/mutate.py --check-anchors   # do they all still apply, new ones with a line?

A CI job that cannot finish inside its timeout is a measurement nobody ever
reads, so the run splits, and a pull request runs the part its change can alter:

    python3 scripts/mutate.py --select --base origin/main  # which faults that is
    python3 scripts/mutate.py --plan-shards          # how many shards the list needs
    python3 scripts/mutate.py --shard 3/10           # one of them, in its own job
    python3 scripts/mutate.py --cover <workflow.yml> # do the shards cover it all?

Splitting a measurement is how a measurement goes quietly missing — a matrix
that loses an entry leaves faults nobody injects, and every job that did run is
still green. `--cover` reads the workflow and adds the shards back up, so the
workflow has to prove it ran the whole list rather than assert it.
"""
import argparse
import ast
import collections
import concurrent.futures
import functools
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

SELF = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SELF)


@functools.lru_cache(maxsize=None)
def _sibling(name):
    """The module `scripts/<name>.py` beside this file: `catchers`, which reads what
    catches each fault, and `suite_shards`, which reads what the suite's parts cost."""
    spec = importlib.util.spec_from_file_location("daw_" + name, os.path.join(SELF, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def edit(rel, old, new, last=False, may_not_parse=False):
    """A mutation that swaps one exact string in one file.

    `last=True` swaps the LAST occurrence instead of the first, and it exists for
    one case: a mutation that targets THIS file. The anchor is a literal in the
    list above, so it appears before the code it names — `replace(..., 1)` edited
    the mutation's own entry, the product went unchanged, and the fault was
    reported as surviving (or, worse, as killed, when editing the list broke this
    file's syntax and the suite went red for that instead). Every function this
    file mutates in itself lives below the list, so the last occurrence is the
    real one.
    """
    def apply(repo):
        p = os.path.join(repo, rel)
        s = open(p, encoding="utf-8").read()
        if old not in s:
            return f"the anchor is gone from {rel} — update this mutation"
        if last:
            head, _, tail = s.rpartition(old)
            s = head + new + tail
        else:
            s = s.replace(old, new, 1)
        open(p, "w", encoding="utf-8").write(s)
        return None
    # What this mutation needs to still be true of the tree, cheap enough to ask
    # about without running anything. See `--check-anchors`.
    apply.probe = ("text", rel, old, new, last, may_not_parse)
    return apply


def edit_re(rel, pattern, repl, what, count=1):
    """Like `edit`, but the anchor is an EXPRESSION, not a literal.

    It exists for a single class of fault: the ones that have to touch a line
    carrying a number that changes on its own. `EXPECT_CHECKS=553` as a literal
    anchor means that adding a check breaks the fault that verifies the total
    is pinned — and what breaks is precisely the verification that nobody
    deleted checks. It happened three times in one night, with
    `EXPECT_MUTATIONS` and with `EXPECT_CHECKS` twice.

    `what` describes what is expected to be found, so that `--check-anchors`
    says something actionable when it is gone.

    `count` is how many matches it substitutes: one by default, 0 for every
    one. A fault whose defect is the expression's ABSENCE from a file (#184:
    no EARS `SHALL` left in a template) has to take them all, and a `multi()`
    of one literal edit per occurrence breaks as soon as the file gains or
    loses one.
    """
    rx = re.compile(pattern, re.M)

    def apply(repo):
        path = os.path.join(repo, rel)
        text = open(path, encoding="utf-8").read()
        out, n = rx.subn(repl, text, count=count)
        if not n:
            return f"{what} is gone from {rel} — update this mutation"
        if out == text:
            return f"{what} in {rel}: the substitution changed nothing"
        open(path, "w", encoding="utf-8").write(out)
        return None

    apply.probe = ("regex", rel, pattern, repl, what, count)
    return apply


def multi(*parts):
    """Several edits as ONE fault.

    It exists because some defects do not live on one line. The corrective loop
    returns gates in two places — the state on disk and the list of edges that
    return them — and breaking just one is covered by the other: the fault
    survives and the check looks like it cannot fail, when what cannot fail is
    a single edit. The kill map asked for this, which is where it was seen.

    `probe` is the FIRST piece's, because the duplicate checks compare one probe
    with another.
    `probes` is every piece's, and `--check-anchors` asks each of them: a fault
    whose first piece still applies and whose second moved used to pass the
    quick check and die as "the worker died" in the long run (#202).
    """
    def apply(repo):
        for part in parts:
            problem = part(repo)
            if problem:
                return problem
        return None
    apply.probe = getattr(parts[0], "probe", None)
    apply.probes = [getattr(part, "probe", None) for part in parts]
    return apply


def delete(rel):
    def apply(repo):
        p = os.path.join(repo, rel)
        if not os.path.exists(p):
            return f"{rel} does not exist — update this mutation"
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        return None
    apply.probe = ("exists", rel, None)
    return apply


def json_edit(rel, fn):
    def apply(repo):
        p = os.path.join(repo, rel)
        d = json.load(open(p, encoding="utf-8"))
        fn(d)
        json.dump(d, open(p, "w", encoding="utf-8"), indent=2)
        return None
    apply.probe = ("exists", rel, None)
    return apply


def copy_to(src, dest):
    """A mutation that puts a file back somewhere it must not be.

    Not every regression is an edit. This one is a file reappearing at a path
    another tool scans on sight, which is how a plugin that installs correctly
    comes to report an error on every session.
    """
    def apply(repo):
        s, d = os.path.join(repo, src), os.path.join(repo, dest)
        if not os.path.exists(s):
            return f"{src} does not exist — update this mutation"
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copyfile(s, d)
        return None
    apply.probe = ("exists", src, None)
    return apply


def _drop_gate(d):
    d["tiers"]["FEATURE"]["VERIFY->CLOSEOUT"]["gates"] = []


def _drop_quickfix_close(d):
    d["tiers"]["QUICK-FIX"].pop("CODE->CLOSEOUT", None)


def _cursor_open(d):
    d["hooks"]["preToolUse"][0]["failClosed"] = False


def _models_free(d):
    """`size` and `after` of every role in `models.roles` set by whoever sets
    them last (#115)."""
    for role in d["properties"]["models"]["properties"]["roles"]["properties"].values():
        role["properties"]["size"].pop("x-daw-allowed-in")
        for key in ("size", "after"):
            role["properties"][key]["x-daw-merge"] = "own"


def _models_levels(rule):
    """`rule` and what is under it settable at every level (#115), except the
    `subset` lists: the schema check would refuse the whole file over them,
    and the fault would be caught for that and not for its level."""
    if rule.get("x-daw-merge") != "subset":
        rule["x-daw-levels"] = ["organization", "repository", "user"]
    for sub in rule.get("properties", {}).values():
        _models_levels(sub)


MUTATIONS = [
    # ── The defects a real ticket found, one arrow at a time ────────────────
    #
    # Each of these was live, measured on a run, and each reinjection is the
    # only thing standing between the fix and the next refactor.
    ("the helper stops carrying the resumed tier into the header, so the state contradicts its own newest edge",
     edit("daw/scripts/transition.py",
          '        if to_phase != "IDLE" and new_state.get("tier") is None:\n'
          '            new_state["tier"] = run_tier',
          '        if False:\n'
          '            new_state["tier"] = run_tier')),
    ("the helper goes back to guessing which ticket an edge out of IDLE is about",
     edit("daw/scripts/transition.py",
          '            and args.ticket is None and _verb not in ("resume", "resumed")):',
          '            and args.ticket is None and _verb in ("never", "happens")):')),
    ("a resume out of IDLE stops restoring the ticket to the header",
     edit("daw/scripts/transition.py",
          '        if to_phase != "IDLE" and new_state.get("ticket") is None:\n'
          '            new_state["ticket"] = run_ticket',
          '        if False:\n'
          '            new_state["ticket"] = run_ticket')),
    ("a commit no longer has to have been shown to the user",
     edit("daw/scripts/hook-gate.py",
          "        reason = commit_verdict(args.repo, command)",
          "        reason = None")),
    ("a commit shown once opens every commit after it",
     edit("daw/scripts/hook-gate.py",
          "    for path in (proposal, seal):    # spent: the next commit is proposed afresh",
          "    for path in ():                 # spent: the next commit is proposed afresh")),
    ("the commit gate stops comparing what was shown with what is being committed",
     edit("daw/scripts/hook-gate.py",
          "    if require_seal and sealed != digest:",
          "    if False:")),
    ("the spent proposal is consumed on the gate's word again, not the commit's",
     # The measured defect: git fails after the allow and the approval is no
     # longer there. Here the consumption stops checking whether HEAD carries
     # the approved bytes.
     edit("daw/scripts/hook-gate.py",
          '    if hashlib.sha256(head.strip().encode("utf-8")).hexdigest() != digest:\n'
          '        return\n',
          "")),
    ("the post hook stops asking whether an approved commit has landed",
     edit("daw/scripts/hook-gate.py",
          "        consume_spent_proposal(args.repo)",
          "        pass")),
    ("the turn that waits goes back to an arrow in the noise",
     edit("daw/orchestrator.md",
          "## Your turn",
          "## Ending a phase")),
    ("a gated approval can arrive through the picker no hook can see",
     edit("daw/orchestrator.md",
          "**The approvals the hooks measure are answered with a message, never with the picker.**",
          "**Any approval may be taken from the picker like any other answer.**")),
    ("classification happens in IDLE again, and the ok goes back to owing two arrows",
     edit("daw/rules/classify.instructions.md",
          "## Step 0: Enter the phase first",
          "## Step 0: Classify, then enter the phase")),
    ("the orchestrator stops saying when the arrow into CLASSIFY is written",
     edit("daw/orchestrator.md",
          "write `IDLE→CLASSIFY` **in this same response, before the\n    classification work**",
          "transition to `CLASSIFY` once the user has confirmed the classification")),
    ("any pause of the parent authorizes opening a split child",
     edit("daw/scripts/validate-transition.py",
          '        if (entry.get("to") == IDLE and _is_pause(entry)\n'
          '                and "split" in (entry.get("action") or "").lower()):\n'
          '            return entry',
          '        if entry.get("to") == IDLE and _is_pause(entry):\n'
          '            return entry')),
    ("a split child opening stops asking the journal whether the split landed",
     edit("daw/scripts/validate-transition.py",
          "            _split_open_allowed(entry, old_h + appended, len(old_h) + idx)\n"
          "            if state_path:\n"
          "                _split_needs_a_recorded_pause(state_path, entry, dst)",
          "            _split_open_allowed(entry, old_h + appended, len(old_h) + idx)\n"
          "            if False:\n"
          "                _split_needs_a_recorded_pause(state_path, entry, dst)")),
    ("a split child opens in whatever phase the write cares to name",
     edit("daw/scripts/validate-transition.py",
          '    if pause.get("from") != dst:',
          "    if False:")),
    ("a split reclassifies the work on the way into the child",
     edit("daw/scripts/validate-transition.py",
          '    if pause.get("tier") and entry.get("tier") != pause.get("tier"):',
          "    if False:")),
    ("the banner goes back to promising the chain the hook will refuse",
     edit("daw/orchestrator.md",
          "**And under `step-by-step` it promises at most ONE arrow.**",
          "**And under `step-by-step` it may promise the whole of what follows.**")),
    ("the split child is sent back through the CLASSIFY that decides nothing",
     edit("daw/rules/define.instructions.md",
          "2. **Open the sub-ticket, directly in the phase the split paused from.**",
          "2. **Open the sub-ticket through CLASSIFY, like every ticket.**")),
    # The round-4 family: rules that measured zero and vouched anyway.
    ("the backticked test names go back to being invisible to F-VER-06",
     edit("daw/scripts/validate_verify.py",
          '            name = raw.strip("`").rsplit("::", 1)[-1].strip("`")',
          '            name = raw.rsplit("::", 1)[-1]')),
    ("a spec whose promised tests cannot be read goes back to vouching anyway",
     edit("daw/scripts/validate_verify.py",
          "        promised = _promised_tests(spec_text)\n        if not promised:",
          "        promised = _promised_tests(spec_text)\n        if False:")),
    ("a PRD parsing to zero IDs clears the whole battery again",
     edit("daw/scripts/validate_prd.py",
          '        empty = [p for p, items in (("FR", frs), ("NFR", nfrs), ("AC", acs)) if not items]',
          "        empty = []")),
    ("spec coverage is declared against a PRD that parsed to nothing again",
     edit("daw/scripts/validate_spec.py",
          "        if not frs or not acs:",
          "        if False:")),
    # The pr gate and its receipt (round 4: the merge deletes the branch and the check went blind).
    ("the pr gate goes back to resolving through whatever branch the repo is on",
     edit("daw/scripts/validate-transition.py",
          "        if isinstance(rec, dict) and rec.get(\"number\"):",
          "        if False:")),
    ("the pr receipt is never written when the gate is earned",
     edit("daw/scripts/validate-transition.py",
          "        if ticket:\n            try:\n                path = _pr_receipt_path(root, ticket)",
          "        if False:\n            try:\n                path = _pr_receipt_path(root, ticket)")),
    ("a receipt naming another ticket's pull request passes as evidence",
     edit("daw/scripts/validate-transition.py",
          "    if not _branch.ticket_names_branch(ticket, head):",
          "    if False:")),
    # #95: the substring test, back at each gate's call site. T-1 then closes
    # on T-11's pull request, and on the index's own `chore/T-1-row-*` one.
    ("the pr gate's receipt check goes back to a substring of the branch",
     edit("daw/scripts/validate-transition.py",
          "    if not _branch.ticket_names_branch(ticket, head):",
          "    if ticket.lower() not in head.lower():")),
    # #107: the family's one question is `forge.merged_pr_for`.
    ("the family gate goes back to a substring of the branch",
     edit("daw/scripts/forge.py",
          "    return daw_branch.ticket_names_branch(ticket, head)",
          '    return ticket.lower() in str(head or "").lower()')),
    # #95 review: GitHub's `head:` search may match whole branch names only,
    # so a merge it misses must still be found by the plain merged listing.
    ("the family gate trusts the head: search alone and refuses merges it misses",
     edit("daw/scripts/forge.py",
          '"--limit", "100"], ["--limit", "1000"])\n',
          '"--limit", "100"],)\n')),
    ("a pull request closed without merging satisfies the receipt check",
     edit("daw/scripts/validate-transition.py",
          '    if pr.get("state") in ("OPEN", "MERGED"):',
          '    if pr.get("state") in ("OPEN", "MERGED", "CLOSED"):')),
    # The merge gate (round 4: the irreversible act ran with no hook watching it).
    ("gh pr merge goes back to running with no hook watching",
     edit("daw/scripts/hook-gate.py",
          "        if _IS_PR_MERGE.search(command):",
          "        if False:")),
    ("a merge proposal written in the same turn passes as seen",
     edit("daw/scripts/hook-gate.py",
          '    if require_seal and sealed != digest:\n'
          '        return (\n'
          '            "DAW: this merge proposal has not been in front of the user yet — it was written "',
          '    if False:\n'
          '        return (\n'
          '            "DAW: this merge proposal has not been in front of the user yet — it was written "')),
    ("the merge approval is consumed whether or not the forge says MERGED",
     edit("daw/scripts/hook-gate.py",
          '    if str(state).upper() != "MERGED":\n        return',
          '    if False:\n        return')),
    ("the post hook stops asking whether an approved merge has landed",
     edit("daw/scripts/hook-gate.py",
          "        consume_spent_merge(args.repo)",
          "        pass")),
    ("the closeout lets a picker answer execute the merge again",
     edit("daw/rules/closeout.instructions.md",
          "merge only after the user confirms **with a message**, and never force",
          "merge as soon as the user picks it, and never force")),
    ("the installer dies silently on a target that is not a git repository",
     edit("install.sh",
          "2>/dev/null | awk '{print $2}' || true)\"",
          "2>/dev/null | awk '{print $2}')\"")),
    ("a directory with no git gets DAW installed and not one word about it",
     edit("install.sh",
          '  echo "  ⚠ This directory is not a git repository. DAW\'s pipeline branches, commits"',
          '  :')),
    ("the installer leaves the installation uncommitted in silence again",
     multi(
         edit("install.sh",
              '      printf "  Commit the installation now? [Y/n] "',
              '      printf "  Files written. [enter] "'),
         edit("install.sh",
              '  echo "  Note: this repo is git-tracked and the installation is not committed."',
              '  echo "  Done."'))),
    ("the installer stops asking where the installation lands",
     edit("install.sh",
          '        echo "  Where should the $DAW_LANDS land?"',
          '        :')),
    ("choosing the setup branch lands the installation on the current branch anyway",
     edit("install.sh",
          '         if git -C "$TARGET" checkout -q -b "$DAW_SETUP_BRANCH" 2>/dev/null; then',
          '         if false; then')),
    # Round 5: the committed installation never reached the remote, the ticket
    # branched off the local base, and the PR showed 66 framework files to the
    # feature's reviewer. Four faults guard the road from that commit to a PR
    # a reviewer can actually read.
    ("the installation is committed on the current branch and the remote hears nothing",
     edit("install.sh",
          '  echo "  ⚠ THIS COMMIT IS NOT ON YOUR REMOTE. YOU MUST GET IT ONTO YOUR DEFAULT"',
          '  :')),
    ("the current-branch push offer says yes and pushes nothing",
     edit("install.sh",
          '          if git -C "$TARGET" push -q origin "$DAW_CURB" 2>/dev/null; then',
          '          if false; then')),
    ("the branch gets created from whatever base happens to be checked out, no questions asked",
     edit("daw/rules/branches.instructions.md",
          "Two questions come BEFORE the branch exists, both out loud:",
          "Create the branch:")),
    ("the closeout's own index commit strands on the machine again",
     edit("daw/rules/closeout.instructions.md",
          "**Then push the branch.**",
          "**Then rest.**")),
    # The same round watched a spec swap "rechazado" for "error" to please a
    # stem the regex could never match, a wrapped bullet hide its sad-path word
    # on line two, a PR born a draft nobody could approve, and a split proposed
    # as 11/6/2 with the big part still over the ceiling that caused it.
    ("the sad-path vocabulary goes back to stems no written word can match",
     edit("daw/scripts/validate_spec.py",
          r"reject\w*|rechaz\w*|",
          "reject|rechaz|")),
    ("a wrapped bullet loses its second line again",
     edit("daw/scripts/validate_spec.py",
          "            if cont and out:",
          "            if cont and False:")),
    ("the pull request is born a draft nobody can approve or merge",
     edit("skills/daw-create-pr/SKILL.md",
          "Create the PR **ready for review — NOT a draft**.",
          "ALWAYS create the PR as a **draft** (`--draft`).")),
    ("the integration box stops asking feedback-or-merge in words",
     edit("daw/rules/closeout.instructions.md",
          "│  Every gate is green. Are you waiting for feedback on    │",
          "│  Where does this land?                                   │")),
    ("an 11/6/2 cut sails through the scope check again",
     edit("daw/rules/define.instructions.md",
          "**And aim for balance.**",
          "**And that is enough.**")),
    # Measured on a workflow-only dependency bump: 21 of 24 shards died red for
    # holding none of the faults the diff named — the guard against measuring
    # nothing refused shards whose empty selection WAS the answer.
    ("a change no fault says anything about dies red instead of saying it injects nothing",
     edit("scripts/mutate.py",
          '"The list is unchanged and the weekly run on main still measures it whole.")\n        return 0\n',
          '"The list is unchanged and the weekly run on main still measures it whole.")\n        return 1\n', last=True)),
    ("an ADR can order the implementation around again",
     edit("daw/scripts/validate_adr.py", "    if offenders:", "    if False:")),
    ("one option is a decision again",
     edit("daw/scripts/validate_adr.py", "    if len(names) >= 2:", "    if len(names) >= 0:")),
    # The WHOLE block, which is how the repo actually was: `plan.instructions.md`
    # named the skill nowhere in its process. Trimming only the first sentence
    # left the rest of the paragraph naming it, and the control — which asks
    # whether the phase routes to the skill — kept passing over a real defect.
    ("PLAN stops asking what it decided that nobody could reconstruct",
     edit_re("daw/rules/plan.instructions.md",
             r"(?s)   \*\*Then ask what step 3 decided.*?(?=\n5\. \*\*Impact check)",
             "",
             "the step that orders writing an ADR disappears from PLAN")),
    ("a split can drop an acceptance criterion and nothing counts",
     edit("daw/scripts/validate_prd.py",
          "            if problems:", "            if False:")),
    ("a split index no longer owes the count of what it replaced",
     edit("daw/scripts/validate_prd.py",
          "        if not total:", "        if False:")),
    ("a run takes three arrows on one \"go ahead\" again",
     edit("daw/scripts/validate-transition.py",
          "        if len(_nh) > len(_oh):\n"
          "            reason = second_arrow_in_one_turn(root, old_state, new_state)",
          "        if False:\n"
          "            reason = second_arrow_in_one_turn(root, old_state, new_state)")),
    ("autopilot gets caught by the rule it opted out of",
     edit("daw/scripts/validate-transition.py",
          '    if daw_state.is_autopilot(autonomy):\n        return None\n    turn = _turn_now(root)',
          '    if autonomy == "never-happens":\n        return None\n    turn = _turn_now(root)')),
    # Both halves together: without a counter, `_turn_now` returns 0 instead of
    # None and `_record_arrow` writes anyway, so the first arrow leaves a mark
    # and the second is refused — in every tool that does not write turns.
    # Mutating only one of the two changes nothing, and a mutation that cannot
    # fail is not evidence of anything.
    ("a missing turn counter refuses every write instead of staying quiet",
     multi(edit("daw/scripts/validate-transition.py",
                "    except (OSError, ValueError):\n        return None\n\n\ndef _record_arrow(root):",
                "    except (OSError, ValueError):\n        return 0\n\n\ndef _record_arrow(root):"),
           edit("daw/scripts/validate-transition.py",
                "    turn = _turn_now(root)\n    if turn is None:\n        return\n    try:\n"
                "        path = os.path.join(root, \".daw-sessions\", \"last-arrow\")",
                "    turn = _turn_now(root)\n    if turn is None:\n        turn = 0\n    try:\n"
                "        path = os.path.join(root, \".daw-sessions\", \"last-arrow\")"))),
    ("a tool stops declaring how it asks, so the question comes out as prose",
     json_edit("adapters/opencode/adapter.json", lambda d: d.pop("choice_prompt", None))),
    ("the orchestrator stops sending anyone to the adapter for its picker",
     edit("daw/orchestrator.md",
          "its name is in that tool's `adapter.json` under `choice_prompt`",
          "ask however you like")),
    ("a sub-ticket bigger than the whole stops being reported",
     edit("daw/scripts/validate_prd.py",
          "            _size_rule(root, ticket, len(acs), None, warn,",
          "            _size_rule(root, ticket, 0, None, warn,")),
    # ── The gate the six tools run ───────────────────────────────────────────
    ("the shared gate stops capping transitions per write",
     edit("daw/scripts/hook-gate.py", "vt.decide_pre(", "vt.decide_pre_UNCAPPED(")),
    # Targets the CALL, not the default. The default is unreachable — both
    # callers pass the value explicitly — so mutating it cannot change
    # behaviour, and a mutation that cannot fail is not evidence of anything.
    ("the pre path stops capping transitions per write",
     edit("daw/scripts/validate-transition.py",
          "        validate(old_state, new_state, graph, tool_name=tool_name, max_appended=1,",
          "        validate(old_state, new_state, graph, tool_name=tool_name, max_appended=None,")),
    ("the gate's fail-closed wrapper becomes fail-open",
     edit("daw/scripts/hook-gate.py",
          '        deny(_argument("--dialect", "standard"), f"DAW could not reach a verdict',
          '        allow(_argument("--dialect", "standard")) or deny("standard", f"DAW could not reach a verdict')),
    ("paths are resolved lexically again (symlinks bypass both guards)",
     edit("daw/scripts/validate-transition.py",
          "    return os.path.realpath(path)", "    return os.path.abspath(path)")),
    ("the source guard forgets every phase but PLAN",
     edit("daw/scripts/validate-transition.py",
          'NO_SOURCE_PHASES = frozenset({"IDLE", "CLASSIFY", "DEFINE", "PLAN", "VERIFY", "DISCOVERY"})',
          'NO_SOURCE_PHASES = frozenset({"PLAN"})')),
    ("IDLE goes back to writing product source with no ticket and no record",
     edit("daw/scripts/validate-transition.py",
          'NO_SOURCE_PHASES = frozenset({"IDLE", "CLASSIFY", "DEFINE", "PLAN", "VERIFY", "DISCOVERY"})',
          'NO_SOURCE_PHASES = frozenset({"CLASSIFY", "DEFINE", "PLAN", "VERIFY", "DISCOVERY"})')),
    ("FREE stops being a phase where code can be written, so the escape hatch is a wall",
     edit("daw/scripts/validate-transition.py",
          'NO_SOURCE_PHASES = frozenset({"IDLE", "CLASSIFY", "DEFINE", "PLAN", "VERIFY", "DISCOVERY"})',
          'NO_SOURCE_PHASES = frozenset({"IDLE", "CLASSIFY", "DEFINE", "PLAN", "VERIFY", "DISCOVERY", "FREE"})')),
    ("the session stops saying that this repo is running without a workflow",
     edit("daw/scripts/session-boot.py",
          '    if phase == "FREE":\n        lines += [\n'
          '            "⚠️ ESTÁS TRABAJANDO SIN WORKFLOW (tier FREE): no gates, no artifacts, nothing is",',
          '    if False:\n        lines += [\n'
          '            "⚠️ ESTÁS TRABAJANDO SIN WORKFLOW (tier FREE): no gates, no artifacts, nothing is",')),
    ("the tiers go back to being typed in the helper instead of read from the graph",
     edit("daw/scripts/transition.py",
          '    return tuple(sorted(set(daw_receipt.TIERS) | {"FREE"}))',
          '    return ("QUICK-FIX", "FIX", "FEATURE", "DISCOVERY")')),
    ("the source guard allows anything again",
     edit("daw/scripts/validate-transition.py",
          "    if phase not in NO_SOURCE_PHASES:\n        return None",
          "    if True:\n        return None")),
    ("an unreadable state reads as a fresh IDLE",
     edit("daw/scripts/validate-transition.py",
          '        raise Block(\n            f"{daw_state.display(state_path)} exists but cannot be read',
          '        return "", _idle_template()  # noqa\n        raise Block(\n            f"{daw_state.display(state_path)} exists but cannot be read')),
    ("only the first path in an event is judged",
     edit("daw/scripts/validate-transition.py",
          "    named = [pth for pth in paths if isinstance(pth, str) and pth]",
          "    named = [pth for pth in paths[:1] if isinstance(pth, str) and pth]")),

    ("the replay judges stamped entries against the empty set again (M1 false positive)",
     edit("daw/scripts/validate-transition.py",
          "        if allowed and stamped not in allowed:",
          "        if stamped not in allowed:")),
    ("a replayed run may mix tickets freely",
     edit("daw/scripts/validate-transition.py",
          "    if not allowed and len(stamped_run) > 1:",
          "    if False:")),
    ("Copilot's user-level hook goes back to drop-in-only resolution",
     edit("adapters/copilot/scripts/pre-tool-use.sh",
          '  if [ -n "${DAW_PLUGIN_ROOT:-}" ] && [ -f "$DAW_PLUGIN_ROOT/daw/scripts/hook-gate.py" ]; then\n'
          '    DAW="$DAW_PLUGIN_ROOT/daw"\n'
          '  else                      # DAW is not reachable from here\n',
          '  if false; then\n'
          '    DAW="$DAW_PLUGIN_ROOT/daw"\n'
          '  else                      # DAW is not reachable from here\n')),
    ("the DEFINE rules go back to 'create-prd automatically validates'",
     edit("daw/rules/define.instructions.md",
          "   never in parallel with `daw-create-prd` — invoke `daw-validate-prd`, which\n",
          "   automatically at the end of `daw-create-prd` via `daw-validate-prd`, which\n")),
    ("a PASSED validation stops leaving its receipt",
     edit("daw/scripts/validate_prd.py",
          '        print(daw_receipt.receipt_line(args.prd, "prd", text, args.tier))',
          "        pass")),
    ("the helper stops asking for the evidence the hook asks for",
     edit("daw/scripts/transition.py",
          "    reason = vt.gate_evidence_missing(\n",
          "    reason = None or (lambda *a: None)(\n")),
    ("the spec, threat and verify gates go back to trusting the boolean",
     edit("daw/scripts/validate-transition.py",
          # Anchored on the first line of the table only: the table grows every
          # time a gate earns a receipt, and pinning all of it meant raising a
          # gate broke the mutation that guards the others.
          '''GATE_EVIDENCE = {"define": _prd_receipt_missing, "spec": _spec_receipt_missing,''',
          '''GATE_EVIDENCE = {"define": _prd_receipt_missing, "_spec": _spec_receipt_missing,''')),
    ("the spec validator stops counting a block's errors against its tests",
     edit("daw/scripts/validate_spec.py",
          "        if errors and len(sad) < len(errors):\n",
          "        if False:\n")),
    ("a component analysed against five STRIDE categories passes as six",
     edit("daw/scripts/validate_threat.py",
          "                if entry is None:\n                    missing.append(cat)\n",
          "                if False:\n                    missing.append(cat)\n")),
    ("the verify validator stops holding coverage to the floor",
     edit("daw/scripts/validate_verify.py",
          "        below = [f\"{k} {v:.0f}%\" for k, v in cov.items() if v < minimum]\n",
          "        below = []\n")),
    ("an Add File patch loses its content again and legal state writes bounce to the shell",
     edit("daw/scripts/hook-gate.py",
          "    if patch_add_content is not None and not isinstance(out.get(\"content\"), str):\n"
          "        out[\"content\"] = patch_add_content\n",
          "")),
    ("--write stops writing and the redirect footgun is the only path",
     edit("daw/scripts/transition.py",
          "            os.replace(tmp, dest)",
          "            pass")),
    ("FREE stops needing the user's words and the model can hand it to itself",
     edit("daw/scripts/validate-transition.py",
          "    _check_free_is_the_users_word(old_state, new_state, appended, replaying=_replaying)\n",
          "")),
    ("the arrow into FREE accepts any wording, so a paraphrase of the user counts as the user asking",
     edit("daw/scripts/validate-transition.py",
          '_FREE_ACTION = re.compile(r"""free\\s*:\\s*.*["“\'«][^"”\'»]{4,}["”\'»]""", re.IGNORECASE | re.DOTALL)',
          '_FREE_ACTION = re.compile(r"""free""", re.IGNORECASE | re.DOTALL)')),
    ("the FREE declaration may hide anywhere inside the action instead of opening it",
     edit("daw/scripts/validate-transition.py",
          "    if not any(_FREE_ACTION.match(a.strip()) for a in actions):",
          "    if not any(_FREE_ACTION.search(a) for a in actions):")),
    ("a ticket leaves CLASSIFY with no name, and every line the user reads afterwards is a reconstruction",
     edit("daw/scripts/validate-transition.py",
          "    _check_the_ticket_has_a_name(new_state, appended, replaying=_replaying)\n",
          "")),
    ("the ticket's name may be blank as long as the field exists, which is the same nothing with a type",
     edit("daw/scripts/validate-transition.py",
          "    if not (isinstance(title, str) and title.strip()):",
          "    if title is None:")),
    ("the name requirement reaches backwards through post mode's replay, and every ticket already "
     "open is refused on every tool call",
     edit("daw/scripts/validate-transition.py",
          "    _check_the_ticket_has_a_name(new_state, appended, replaying=_replaying)",
          "    _check_the_ticket_has_a_name(new_state, appended)")),
    ("FREE's quote requirement reaches backwards through the replay, stranding a run that entered "
     "FREE before the rule existed",
     edit("daw/scripts/validate-transition.py",
          "    _check_free_is_the_users_word(old_state, new_state, appended, replaying=_replaying)",
          "    _check_free_is_the_users_word(old_state, new_state, appended)")),
    ("the commit gate stops reading the trailers, and DAW signs its own commits the way its method forbids",
     edit("daw/scripts/hook-gate.py",
          '    bad = [m.group(0) for m in re.finditer(\n'
          '        r"^[ \\t]*(Co-Authored-By|Signed-off-by-AI|🤖 Generated with[^\\n]*)\\s*:?[^\\n]*$",\n'
          '        body, re.IGNORECASE | re.MULTILINE)]',
          '    bad = []')),
    ("the trailer check goes case-sensitive, and `Co-authored-by` — the spelling the tool actually writes — sails through",
     edit("daw/scripts/hook-gate.py",
          '        body, re.IGNORECASE | re.MULTILINE)]',
          '        body, re.MULTILINE)]')),
    ("ripgrep is a write again: `rg` over the method comes back refused",
     edit("daw/scripts/validate-transition.py",
          'READ_TOOLS = ("rg",)',
          'READ_TOOLS = ()')),
    ("the method guard judges reads again and the agent cannot load the orchestrator",
     edit("daw/scripts/validate-transition.py",
          "    if writing:\n"
          "        for target in targets:\n"
          "            denied = _method_write_denied(target, method, repo)\n"
          "            if denied:\n"
          "                return denied\n",
          "    for target in targets:\n"
          "        denied = _method_write_denied(target, method, repo)\n"
          "        if denied:\n"
          "            return denied\n")),
    ("the helper goes back to printing a state that looks like it landed",
     edit("daw/scripts/transition.py",
          "    if not args.write:",
          "    if False:")),
    ("Copilot's raw-text apply_patch is unjudged again (the M4 hole)",
     edit("daw/scripts/hook-gate.py",
          '    if not paths and raw_args and "*** Begin Patch" in raw_args:',
          '    if False and not paths and raw_args and "*** Begin Patch" in raw_args:')),
    ("the post net stops closing the gitignore window a plugin-born state opens",
     edit("daw/scripts/validate-transition.py",
          "    _ensure_runtime_ignored(state_path)\n",
          "")),
    ("the Copilot installer stops saying that repository hooks need a trusted folder, "
     "and the next person wires the gates where an untrusted clone never runs them",
     edit(".github/INSTALL.md",
          "**Repository hooks load only in a folder the",
          "**Repository hooks load in any folder the")),
    ("the plugin boot stops saying classify-first (the M4 omission)",
     edit("daw/scripts/session-boot.py",
          '            "Work that changes this repo starts by CLASSIFYING it into a ticket and walking the "\n'
          '            "phases — NEVER by writing code first. IDLE does not mean free to code; it means no "\n'
          '            "ticket has been started yet. A hand-written state file that skips the transitions is "\n'
          '            "not a started ticket."\n',
          '            ""\n')),
    ("the plugin boot forgets both prohibitions",
     edit("daw/scripts/session-boot.py",
          "    if not dropped_in:",
          "    if False:")),
    ("the plugin stops registering its skills with OpenCode's discovery",
     edit("adapters/opencode/plugin/daw.js",
          "      if (!config.skills.paths.includes(skills)) config.skills.paths.push(skills)\n",
          "")),
    ("the bootstrap stops forbidding the self-install that broke the plugin promise",
     edit("adapters/opencode/plugin/daw.js",
          '        "The method STAYS with the plugin: do NOT install DAW into this repo — no install.sh, no copying .daw/ or .opencode/. " +\n'
          '        "Where the method\'s documents say `.daw/...`, resolve them under the path above. " +\n'
          '        "Only the ticket\'s folder (daw/tickets/<ID>/, which DAW writes and commits), the context file and the phase artifacts (docs/) belong in the repo.",\n',
          '')),
    ("the bootstrap lets DAW content leak into the project's context file",
     edit("adapters/opencode/plugin/daw.js",
          '        "The context file (AGENTS.md) is the PROJECT\'s, not DAW\'s: if it is missing, gather the stack and conventions " +\n'
          '        "from the user and write it as a plain project file. Never put DAW content in it — no DAW blocks, no DAW " +\n'
          '        "template boilerplate, no references to DAW or its phases. A reader without the plugin must see an ordinary repo.",\n',
          '')),
    ("a Claude drop-in hook command loses its quotes, and a path with a space runs nothing",
     edit("adapters/claude/settings.json",
          '"command": "bash \\"${CLAUDE_PROJECT_DIR}/.claude/hooks/validate-state-transition.sh\\""',
          '"command": "bash ${CLAUDE_PROJECT_DIR}/.claude/hooks/validate-state-transition.sh"')),
    ("a Claude plugin hook command loses its quotes",
     edit("adapters/claude/plugin-hooks.json",
          '"command": "bash \\"${CLAUDE_PLUGIN_ROOT}/adapters/claude/hooks/user-turn.sh\\""',
          '"command": "bash ${CLAUDE_PLUGIN_ROOT}/adapters/claude/hooks/user-turn.sh"')),
    ("the uninstall forgets the unquoted blocks older Claude drop-ins wired",
     edit("scripts/uninstall_repo.py",
          "for b in legacy.get(key, {}).get(event, [])}",
          "for b in []}")),
    ("a drop-in's bootstrap tells the model not to install the DAW it installed",
     edit("adapters/opencode/plugin/daw.js",
          '  const dropin = daw === join(directory, ".daw")\n',
          '  const dropin = false\n')),
    ("a drop-in's bootstrap stops naming .daw/orchestrator.md",
     edit("adapters/opencode/plugin/daw.js",
          "read .daw/orchestrator.md and follow its Boot Sequence",
          "read the orchestrator and follow its Boot Sequence")),
    ("the OpenCode drop-in instructions go back to counting 17 skills",
     edit(".opencode/INSTALL.md", "Method, plugin, 22 skills,", "Method, plugin, 17 skills,")),
    ("the OpenCode drop-in instructions stop saying the plugin loads under V2",
     edit(".opencode/INSTALL.md", "loads\nunder V1 and V2, from the same file", "loads\nunder V1, from the same file")),
    ("the bootstrap never reaches the first user message",
     edit("adapters/opencode/plugin/daw.js",
          "      firstUser.parts.unshift({ ...ref, type: \"text\", text })",
          "      return")),
    ("the plugin forgets the global method and only ever looks in the repo",
     edit("adapters/opencode/plugin/daw.js",
          '    join(here, "..", "daw"),            // global install: ~/.config/opencode/plugins/ → ~/.config/opencode/daw\n',
          '')),
    ("the recovery advice points at git for a file git never had",
     edit("daw/scripts/hook-gate.py",
          "The user's recovery is restoring their own backup",
          "The user's recovery is `git checkout -- .daw-state.json`, or restoring their own backup")),

    # ── Dialects ─────────────────────────────────────────────────────────────
    # Reaching the generic envelope spec because nothing matched looks exactly
    # like reaching it on purpose, and the flag is the other way in.
    ("a dialect two hooks pass stops being declared at all",
     edit("daw/scripts/hook-gate.py", '    "cursor": {"name": "tool_name", "args": "tool_input"},\n', "")),
    ("the gate takes any dialect string again, generic envelope and all",
     edit("daw/scripts/hook-gate.py",
          'ap.add_argument("--dialect", choices=tuple(DIALECTS), default="standard")',
          'ap.add_argument("--dialect", default="standard")')),
    ("Copilot stops parsing its double-encoded toolArgs",
     edit("daw/scripts/hook-gate.py",
          '    if spec.get("args_is_json_string") and isinstance(args, str):',
          '    if False and isinstance(args, str):')),
    ("Codex stops reading paths out of apply_patch",
     edit("daw/scripts/hook-gate.py",
          '    if spec.get("apply_patch") and not paths:',
          '    if False and not paths:')),
    ("Copilot's refusal goes back to the wrong keys",
     edit("daw/scripts/hook-gate.py",
          '        print(json.dumps({"permissionDecision": "deny",',
          '        print(json.dumps({"decision": "block",')),
    ("OpenCode registers its boot under a key that is never called",
     edit("adapters/opencode/plugin/daw.js", "    event: async ({ event }) => {",
          '    "session.created": async ({ event }) => {')),
    ("OpenCode stops gating apply_patch",
     edit("adapters/opencode/plugin/daw.js",
          'const WRITE_TOOLS = new Set(["write", "edit", "apply_patch"])',
          'const WRITE_TOOLS = new Set(["write", "edit"])')),
    # V1 walks every export, the V2 default among them: one it cannot call
    # stops the module loading, and every V1 gate with it.
    ("OpenCode's V2 default export is one V1 cannot load",
     edit("adapters/opencode/plugin/daw.js",
          'export default { id: "daw", server: DawPlugin, setup }',
          'export default { id: "daw", setup }')),
    # OpenCode V2 runs none of the V1 hooks above: its gates are registered
    # from `setup`, and each of these leaves V1 green while V2 enforces nothing.
    ("OpenCode V2's plugin stops judging writes before they happen",
     edit("adapters/opencode/plugin/daw.js",
          '  await ctx?.tool?.hook?.("execute.before", async (event) => {',
          '  await ctx?.tool?.nohook?.("execute.before", async (event) => {')),
    ("OpenCode V2 stops gating its patch tool",
     edit("adapters/opencode/plugin/daw.js",
          'const V2_WRITE_TOOLS = new Set(["patch"])',
          'const V2_WRITE_TOOLS = new Set([])')),
    ("a namespaced V2 tool id is matched whole, and gates nothing",
     edit("adapters/opencode/plugin/daw.js",
          'const toolId = (tool) => String(tool ?? "").split(".").pop()',
          'const toolId = (tool) => String(tool ?? "")')),
    ("OpenCode V2 stops revalidating the state after a write",
     edit("adapters/opencode/plugin/daw.js",
          '  await ctx?.tool?.hook?.("execute.after", async (event) => {',
          '  await ctx?.tool?.nohook?.("execute.after", async (event) => {')),
    ("OpenCode V2's post net stops watching the shell that forges a state",
     edit("adapters/opencode/plugin/daw.js",
          '"bash", "shell"])',
          '"bash"])')),
    ("OpenCode V2 throws its post-write verdict into a log the model never reads",
     edit("adapters/opencode/plugin/daw.js",
          '      event.result = appendText(event.result, text)',
          '      console.error(text)')),
    ("OpenCode V2 stops counting the user's turns",
     edit("adapters/opencode/plugin/daw.js",
          '  await ctx?.session?.hook?.("prompt", async () => {',
          '  await ctx?.session?.hook?.("chat.message", async () => {')),
    ("OpenCode V2's bootstrap never reaches the first user message",
     edit("adapters/opencode/plugin/daw.js",
          '    prefix(users[0], text)\n',
          '    return\n')),
    ("OpenCode V2 doubles the bootstrap on every request",
     edit("adapters/opencode/plugin/daw.js",
          '    if (!text || said(users[0], BOOT_MARK)) return',
          '    if (!text) return')),
    ("OpenCode V2 stops registering the packaged skills",
     edit("adapters/opencode/plugin/daw.js",
          '      editor.source({ type: "directory", path: skills })\n',
          '')),
    ("OpenCode V2 stops hearing the compaction",
     edit("adapters/opencode/plugin/daw.js",
          '        if (ev?.type === "session.compaction.ended") flags.compacted = true',
          '        if (ev?.type === "session.never-happens") flags.compacted = true')),
    ("OpenCode V2's read-only agents keep an unrestricted shell",
     edit("adapters/opencode/plugin/daw.js",
          '  { action: "shell", resource: "*", effect: "ask" },\n',
          '')),
    ("OpenCode V2 never edits its agents' permissions",
     edit("adapters/opencode/plugin/daw.js",
          '  await ctx?.agent?.transform?.((draft) => {',
          '  await ctx?.agent?.notransform?.((draft) => {')),
    ("OpenCode V2 builds its agents before DAW's rules are registered",
     edit("adapters/opencode/plugin/daw.js",
          '  await ctx?.agent?.reload?.()\n',
          '')),
    ("OpenCode V2 builds its skills before DAW's are registered",
     edit("adapters/opencode/plugin/daw.js",
          '  await ctx?.skill?.reload?.()\n',
          '')),
    ("OpenCode V2 makes the agent that writes code read-only too",
     edit("adapters/opencode/plugin/daw.js",
          '      if (!agent.readonly) continue\n',
          '')),
    ("OpenCode V2 judges read-only from nothing but the installed edit: deny",
     edit("adapters/opencode/plugin/daw.js",
          '          ? !tools.split(/[,\\s]+/).some((t) => WRITING_TOOLS.includes(t))',
          '          ? false')),
    ("a plugin install under OpenCode V2 has no verifier to spawn",
     edit("adapters/opencode/plugin/daw.js",
          '      if (!present && agent.id !== "daw-module-verifier") continue',
          '      if (!present) continue')),
    ("OpenCode V2's agent transform reaches into agents that are not DAW's",
     edit("adapters/opencode/plugin/daw.js",
          "        if (!/^daw-.+\\.md$/.test(file)) continue",
          "        if (!/\\.md$/.test(file)) continue")),
    ("OpenCode V2 skips a missing tool domain in silence",
     edit("adapters/opencode/plugin/daw.js",
          '  if (typeof ctx?.tool?.hook !== "function")\n',
          '  if (false)\n')),
    ("the gate stops reading paths out of OpenCode's patchText",
     edit("daw/scripts/hook-gate.py",
          '    if spec.get("patch_text") and isinstance(args.get("patchText"), str):',
          '    if False and isinstance(args.get("patchText"), str):')),
    ("a decoy path beside OpenCode's patchText hides the file it writes",
     edit("daw/scripts/hook-gate.py",
          '    if spec.get("patch_text") and isinstance(args.get("patchText"), str):',
          '    if spec.get("patch_text") and not paths and isinstance(args.get("patchText"), str):')),
    ("Cursor's post net moves back to an event that cannot block",
     json_edit("adapters/cursor/hooks.json",
               lambda d: d["hooks"].update({"afterFileEdit": d["hooks"].pop("postToolUse")}))),
    ("Cursor stops failing closed",
     json_edit("adapters/cursor/hooks.json", _cursor_open)),
    ("Cursor's sessionStart is unwired again",
     json_edit("adapters/cursor/hooks.json", lambda d: d["hooks"].pop("sessionStart"))),
    ("the session nudge is emitted in one shape for every tool",
     edit("daw/scripts/session-boot.py", '    if fmt == "cursor":',
          '    if False:')),

    # ── The state machine ────────────────────────────────────────────────────
    ("the tier lock runs after the early return again",
     edit("daw/scripts/validate-transition.py",
          "    _check_tier(old_state, new_state, appended)", "    pass")),
    ("the idle invariant is checked only on the edge that lands there",
     edit("daw/scripts/validate-transition.py",
          "    _check_idle_invariant(new_state)", "    pass")),
    ("the tier type check accepts falsy poison values",
     edit("daw/scripts/validate-transition.py",
          "    if raw_new is not None and not (isinstance(raw_new, str) and raw_new):",
          "    if False:")),
    ("history stops being append-only",
     edit("daw/scripts/validate-transition.py", "    if new_h[: len(old_h)] != old_h:",
          "    if False:")),
    ("timestamps stop being validated",
     edit("daw/scripts/validate-transition.py",
          "    if not isinstance(ts, str) or not _ISO8601.match(ts):", "    if False:")),
    ("a closed ticket is no longer replayed",
     edit("daw/scripts/validate-transition.py",
          "    if resets[-1] == len(history) - 1:", "    if False:")),
    ("a gated edge stops requiring its gate",
     json_edit("daw/rules/transition-graph.json", _drop_gate)),
    ("QUICK-FIX loses the edge that lets it finish",
     json_edit("daw/rules/transition-graph.json", _drop_quickfix_close)),

    # ── Regressions introduced by the fix for something else ─────────────────
    # Every one of these was created by a change that closed a different hole.
    # That is the failure mode this list exists for now: not the original bug,
    # but the one its repair invents.
    ("`resume` stops requiring that a pause happened",
     edit("daw/scripts/validate-transition.py",
          "    paused_at = _paused_at(history, upto, entry.get(\"ticket\"))",
          "    paused_at = entry.get('to')  # noqa")),
    ("`resume` stops requiring the phase it was paused at",
     edit("daw/scripts/validate-transition.py",
          "    if paused_at != dst:", "    if False:")),
    ("post mode's compatibility hatch stops checking the phase",
     edit("daw/scripts/validate-transition.py",
          '            and disk_state.get("phase", IDLE) == IDLE):', "            ):")),
    # (Removed: putting `.daw` back in ALLOWED_WIRING_DIRS no longer changes
    # anything — `enforcement_write_denied` refuses the method before that list
    # is consulted, in every phase. A mutation that cannot fail measures nothing,
    # and the list IS the coverage figure. What it used to test is covered by
    # "the method itself stops being sealed" and "the pipeline can edit the rules
    # that stop it again".)
    ("the pause protocol's own directory is no longer writable",
     edit("daw/scripts/validate-transition.py",
          '    ".daw-paused", ".daw-sessions", ".daw-work",',
          '    ".daw-sessions", ".daw-work",')),

    # ── The installer ────────────────────────────────────────────────────────
    ("the wiring is copied without claiming it",
     edit("scripts/install_target.py",
          "                if claim(key, sp, dp, manifest, collisions, w[\"to\"],\n"
          "                         ours_if_unknown=had_manifest):",
          "                if True:")),
    ("directory comparison goes back to one-directional",
     edit("scripts/install_target.py", "    if _relfiles(a) != _relfiles(b):", "    if False:")),
    ("the session id is used as a filename unsanitised",
     edit("daw/scripts/session-boot.py",
          '    session_id = safe_id(args.session_id) if args.session_id else ""',
          '    session_id = args.session_id or ""')),
    ("the gitignore check matches comments again",
     edit("daw/scripts/session-boot.py",
          "        rules = {ln.strip() for ln in existing.splitlines()\n"
          "                 if ln.strip() and not ln.lstrip().startswith(\"#\")}",
          "        rules = set(existing.split())")),
    ("the manifest is never written",
     edit("scripts/install_target.py", "        with open(os.path.join(repo, MANIFEST), \"w\", encoding=\"utf-8\") as fh:",
          "        return\n        with open(os.path.join(repo, MANIFEST), \"w\", encoding=\"utf-8\") as fh:")),
    ("agent frontmatter is emitted unquoted again",
     edit("scripts/install_target.py", "    return json.dumps(str(v), ensure_ascii=False)",
          "    return str(v)")),

    # ── The wiring that nothing ever executed ────────────────────────────────
    # check_adapter drives each tool's PRE hook. Nothing drove the post hooks,
    # session-start, enforce or pre-compact — they were syntax-checked and never
    # run, so any of them could be neutralised in silence.
    ("Claude's post-write net is neutralised",
     edit("adapters/claude/hooks/validate-state-postwrite.sh",
          'exec python3 "$DAW/scripts/hook-gate.py" --mode post',
          'exit 0\nexec python3 "$DAW/scripts/hook-gate.py" --mode post')),
    ("Codex's post-write net is neutralised",
     edit("adapters/codex/hooks/post-write.sh",
          'exec python3 "$GATE" --dialect codex --mode post',
          'exit 0\nexec python3 "$GATE" --dialect codex --mode post')),
    ("Claude's session boot never runs",
     edit("adapters/claude/hooks/session-start.sh",
          'exec python3 "$BOOT"', 'exit 0\nexec python3 "$BOOT"')),
    ("apply_patch stops recognising a modified file",
     edit("daw/scripts/hook-gate.py", '"*** Update File: "', '"*** NEVER MATCHES: "')),
    ("an edit's replacement text is read as the whole file",
     edit("daw/scripts/hook-gate.py",
          'CONTENT_KEYS = ("content", "contents", "text", "patchText")',
          'CONTENT_KEYS = ("content", "contents", "text", "newString", "patchText")')),
    ("the camelCase edit pair stops being understood",
     edit("daw/scripts/hook-gate.py",
          '    if "old_string" not in out and isinstance(args.get("oldString"), str):',
          "    if False:")),
    ("Cursor's refusal loses the field Cursor reads",
     edit("daw/scripts/hook-gate.py", '        print(json.dumps({"permission": "deny",',
          '        print(json.dumps({"denied": True,')),
    ("Gemini's refusal loses the field Gemini reads",
     edit("daw/scripts/hook-gate.py", '        print(json.dumps({"decision": "deny", "reason": reason}))',
          '        print(json.dumps({"verdict": "deny", "reason": reason}))')),
    ("Codex's refusal loses its permissionDecision",
     edit("daw/scripts/hook-gate.py", '            "permissionDecision": "deny",',
          '            "permission": "deny",')),
    ("Cursor stops being told a write is allowed",
     edit("daw/scripts/hook-gate.py", '        print(json.dumps({"permission": "allow"}))',
          "        pass")),
    ("QUICK-FIX stops guarding security-sensitive paths",
     edit("daw/scripts/validate-transition.py",
          "QUICKFIX_SENSITIVE = (", "QUICKFIX_SENSITIVE = ()\nUNUSED_SENSITIVE = (")),
    ("the QUICK-FIX ceiling stops being a ceiling",
     edit("daw/scripts/validate-transition.py",
          "QUICKFIX_LOC_LIMIT = 10", "QUICKFIX_LOC_LIMIT = 10_000")),
    # The guard can also stop mattering without being edited at all: nothing has
    # to call it. That is how it held for one tool and for nobody else.
    ("nothing asks the shared gate about the QUICK-FIX scope any more",
     edit("daw/scripts/validate-transition.py",
          "        reason = quickfix_scope_denied(target, root, disk)\n        if reason:\n            return reason",
          "        pass")),
    ("the concurrent-session warning can never fire",
     edit("daw/scripts/session-boot.py", "STALE_SECONDS", "UNUSED_STALE")),

    # ── The prose contradicting itself ───────────────────────────────────────
    ("CODE goes back to one commit for the whole implementation",
     edit("daw/rules/code.instructions.md",
          "one commit per block, plus whatever the",
          "one commit for the whole implementation, not one per block, plus whatever the")),
    ("the block loop stops committing the block it just closed",
     edit("daw/rules/code.instructions.md",
          '7. **Commit the block** with `Skill(skill="daw-commit")`',
          "7. **Leave the block for the closeout to commit**")),

    # ── Stale bases, stranded branches ───────────────────────────────────────
    ("branches are cut from the local base again, not the fetched one",
     edit("daw/rules/branches.instructions.md",
          "git switch -c feat/{ticket}-short-name origin/{base}",
          "git switch -c feat/{ticket}-short-name {base}")),
    ("nothing measures how far the base moved while the branch sat there",
     edit("daw/rules/branches.instructions.md",
          "git rev-list --count HEAD..origin/{base}      # commits the base gained since",
          "# (skip the drift check)")),
    ("CLOSEOUT stops asking where the branch lands",
     edit("daw/rules/closeout.instructions.md",
          "## Step 4: Integration — where does this branch land? (MANDATORY)",
          "## Step 4: Notes")),
    ("the closeout drops the Integration line, so the step can be skipped quietly",
     edit("daw/rules/closeout.instructions.md",
          "│  Integration: [merged into X | on the PR | next ticket   │",
          "│                                                          │")),

    # ── Unfinished sub-tickets ───────────────────────────────────────────────
    ("the boot stops looking for sub-tickets nobody ran",
     edit("daw/scripts/session-boot.py",
          # Anchored on the call, not on the `if` above it: that line now carries
          # the pull-request notice too, and pinning both meant adding a second
          # thing to the same branch broke the mutation guarding the first.
          "        pending = pending_subtickets(repo)",
          "        pending = []")),
    ("a closed sub-ticket keeps being offered (the history's ticket is ignored)",
     edit("daw/scripts/session-boot.py",
          "        if ticket in left or ticket == active:",
          "        if ticket == active:")),
    ("the sub-ticket pattern widens and swallows DISCOVERY's numbered PRDs",
     edit("daw/scripts/session-boot.py",
          r'r"^prd-(.+[0-9])([a-z])\.md$"',
          r'r"^prd-(.+?)-?([a-z0-9]+)\.md$"')),
    ("a history entry may name any ticket it likes",
     edit("daw/scripts/validate-transition.py",
          "    _check_entry_ticket(old_state, new_state, appended)\n", "")),

    # ── Error paths ──────────────────────────────────────────────────────────
    ("a documented error no longer has to be tested (the gap that reached VERIFY)",
     edit("daw/rules/validation-rules.instructions.md",
          "| F-SPEC-16 | Documented error with no test |",
          "| W-SPEC-16 | Documented error with no test |")),
    ("F-SPEC-16 drops out of the spec validator's FAIL table",
     edit("skills/daw-validate-spec/SKILL.md",
          "| F-SPEC-16 | A block documents an error that appears in no test of that block | all tiers |\n",
          "")),
    ("F-SPEC-16 is listed but the spec validator's FIX path cannot evaluate it",
     edit("daw/scripts/validate_spec.py",
          '        units = [("Fix-plan", text)]', "        pass")),
    ("ACs go back to free prose, where a missing failure case is invisible",
     edit("daw/rules/validation-rules.instructions.md",
          "| F-PRD-09 | AC not in EARS form |", "| W-PRD-09 | AC not in EARS form |")),
    ("the rule catalog grows a rule that no range asks for",
     edit("daw/rules/validation-rules.instructions.md",
          "| F-SPEC-16 | Documented error with no test |",
          "| F-SPEC-28 | Documented error with no test |")),

    # ── The reasoning behind the method ──────────────────────────────────────
    ("a decision is documented with only its upside",
     edit("docs/RATIONALE.md",
          "**The cost.** A whole class of vulnerability",
          "**Also worth knowing.** A whole class of vulnerability")),
    ("RATIONALE.md disappears while the README still points at it",
     delete("docs/RATIONALE.md")),

    # ── The repo's own tooling ───────────────────────────────────────────────
    ("nothing invokes daw-context-check, so it never runs",
     edit("daw/rules/classify.instructions.md",
          'Invoke `Skill(skill="daw-context-check")`', "Consider the stack sufficient")),
    ("the skill loses the restriction that keeps it from bloating the context file",
     edit("skills/daw-context-check/SKILL.md",
          "never proposes prose, conventions, architecture",
          "may also propose prose, conventions, architecture")),
    ("a declined recommendation stops being mentioned at boot",
     edit("daw/scripts/session-boot.py",
          '    declined = [d for d in all_declined if d[1] != "init"]', "    declined = []")),
    ("a declined /daw-init is offered again at every boot",
     edit("daw/scripts/session-boot.py",
          'if phase != "IDLE" or any(key == "init" for _, key, _ in declined):',
          'if phase != "IDLE":')),
    ("an invalid .daw/config.yml is read as if it were valid",
     edit("daw/scripts/daw_config.py",
          '    if errors:\n        raise Invalid("; ".join(errors))\n', "")),
    # ── The config's levels (#98): one fault for each refusal ─────────────────
    ("anchors, aliases and tags are read as plain words in the config",
     edit("daw/scripts/daw_config.py",
          '    if raw[0] in "&*!|>[{-@`%":\n', "    if False:\n")),
    ("a flow list may hold a list or a mapping in the config",
     edit("daw/scripts/daw_config.py",
          '        elif ch in "[{":\n            raise Invalid',
          '        elif False:\n            raise Invalid')),
    ("text after a flow list is dropped instead of refused",
     edit("daw/scripts/daw_config.py",
          "            if rest and not rest.startswith(\"#\"):\n"
          "                raise Invalid(\"line %d: text after the closing `]`\"",
          "            if False:\n"
          "                raise Invalid(\"line %d: text after the closing `]`\"")),
    ("an empty flow list item is read as an empty string",
     edit("daw/scripts/daw_config.py",
          "                if not item.strip():\n", "                if False:\n")),
    ("a flow list never closed is read as far as it goes",
     edit("daw/scripts/daw_config.py",
          '    raise Invalid("line %d: the list is never closed" % lineno)\n',
          "    return [_scalar(item, lineno) for item in items + [buf] if item.strip()]\n")),
    ("a tab in the indentation of the config is read as a space",
     edit("daw/scripts/daw_config.py",
          '        if "\\t" in lead:\n', "        if False:\n")),
    ("a second document in the config is read as more of the first",
     edit("daw/scripts/daw_config.py",
          '            if seen and line.rstrip() == "---":\n', "            if False:\n")),
    ("text after `...` in the config is read as more settings",
     edit("daw/scripts/daw_config.py",
          "        if ended:\n            raise Invalid", "        if False:\n            raise Invalid")),
    ("nesting deeper than four levels is read in the config",
     edit("daw/scripts/daw_config.py",
          "                    if depth + 1 > MAX_DEPTH:\n", "                    if False:\n")),
    ("a key with nothing under it is read as empty in the config",
     edit("daw/scripts/daw_config.py",
          "            else:\n                raise Invalid(\"line %d: `%s` has no value\" % (pline, key))\n",
          "            else:\n                pending = None\n")),
    ("a last key with nothing under it is read as empty in the config",
     edit("daw/scripts/daw_config.py",
          "    if pending is not None:\n        raise Invalid",
          "    if False:\n        raise Invalid")),
    ("uneven indentation in the config is read as some level",
     edit("daw/scripts/daw_config.py",
          "        if indent != frame[0]:\n", "        if False:\n")),
    ("a mapping line inside a block list is read as an item",
     edit("daw/scripts/daw_config.py",
          "            if not item:\n                raise Invalid(\"line %d: expected a list item",
          "            if False:\n                raise Invalid(\"line %d: expected a list item")),
    ("a block list may hold a mapping, a list or nothing in the config",
     edit("daw/scripts/daw_config.py",
          '            if (_empty(raw) or raw[0] in "[{-"\n',
          '            if False and (_empty(raw) or raw[0] in "[{-"\n')),
    ("a list item where a key belongs is read in the config",
     edit("daw/scripts/daw_config.py",
          "        if item:\n            raise Invalid(\"line %d: a list item where",
          "        if False:\n            raise Invalid(\"line %d: a list item where")),
    ("a nested key written twice in the config keeps the last value",
     edit("daw/scripts/daw_config.py",
          "        if key in container:\n", "        if False:\n")),
    ("a version 1 file may nest and hold lists",
     edit("daw/scripts/daw_config.py",
          '    if _same(data.get("version"), 1):\n        _flat(data, lines)\n', "")),
    ("a schema that is not an object is read as one",
     edit("daw/scripts/daw_config.py",
          "    if not isinstance(schema, dict):\n        raise Invalid(\"the schema is not an object\")\n",
          "")),
    ("a schema key that is not an object is read as one",
     edit("daw/scripts/daw_config.py",
          "        if not isinstance(rule, dict):\n            raise Invalid", 
          "        if False:\n            raise Invalid")),
    ("a schema key with an unknown keyword loads",
     edit("daw/scripts/daw_config.py",
          "        bad = set(rule) - RULE_KEYWORDS\n", "        bad = set()\n")),
    ("a schema key without x-daw-levels loads, settable at every level",
     multi(edit("daw/scripts/daw_config.py",
                '        if "x-daw-levels" not in rule:\n', "        if False:\n"),
           edit("daw/scripts/daw_config.py",
                '        levels = rule["x-daw-levels"]\n',
                '        levels = rule.get("x-daw-levels", list(LEVELS))\n'))),
    ("a schema key with wrong x-daw-levels loads",
     edit("daw/scripts/daw_config.py",
          "        if (not isinstance(levels, list) or not levels",
          "        if False and (not isinstance(levels, list) or not levels")),
    ("a schema key without x-daw-merge loads, as `own`",
     multi(edit("daw/scripts/daw_config.py",
                '        if "x-daw-merge" not in rule:\n', "        if False:\n"),
           edit("daw/scripts/daw_config.py",
                '        how = rule["x-daw-merge"]\n',
                '        how = rule.get("x-daw-merge", "own")\n'))),
    ("a schema key with an unknown x-daw-merge loads",
     edit("daw/scripts/daw_config.py",
          "        if how not in MERGES:\n", "        if False:\n")),
    ("a leaf settable where its parent is not loads",
     edit("daw/scripts/daw_config.py",
          "        if parent is not None and not set(levels) <= set(parent[1]):\n",
          "        if False:\n")),
    ("a `fixed` key other levels may set loads",
     edit("daw/scripts/daw_config.py",
          '        if how == "fixed" and levels != ["organization"]:\n', "        if False:\n")),
    ("list items with an unknown keyword load",
     edit("daw/scripts/daw_config.py",
          '            bad = set(rule["items"]) - ITEM_KEYWORDS\n', "            bad = set()\n")),
    ("an object that merges like a leaf loads",
     edit("daw/scripts/daw_config.py",
          '            if how not in ("own", "fixed"):\n', "            if False:\n")),
    ("`lower` or `higher` on a non-integer loads",
     edit("daw/scripts/daw_config.py",
          '        if how in ("lower", "higher") and rule.get("type") != "integer":\n',
          "        if False:\n")),
    ("`subset` or `superset` on a non-array loads",
     edit("daw/scripts/daw_config.py",
          '        if how in ("subset", "superset") and rule.get("type") != "array":\n',
          "        if False:\n")),
    ("`stricter-enum` without an enum loads",
     edit("daw/scripts/daw_config.py",
          '        if how == "stricter-enum" and not (isinstance(rule.get("enum"), list)',
          '        if False and (isinstance(rule.get("enum"), list)')),
    ("`allowed-in` without its organization list loads",
     edit("daw/scripts/daw_config.py",
          "            if not _holds_allowed(", "            if False and not _holds_allowed(")),
    ("x-daw-allowed-in on another key loads and is ignored",
     edit("daw/scripts/daw_config.py",
          '        elif "x-daw-allowed-in" in rule:\n', "        elif False:\n")),
    ("a type the validator does not know passes every value",
     edit("daw/scripts/daw_config.py",
          '    if rule.get("type") is not None and not isinstance(rule.get("type"), list) and kind is None:\n',
          "    if False:\n")),
    ("a value under its minimum is read in the config",
     edit("daw/scripts/daw_config.py",
          '        if "minimum" in rule and value < rule["minimum"]:\n', "        if False:\n")),
    ("a value over its maximum is read in the config",
     edit("daw/scripts/daw_config.py",
          '        if "maximum" in rule and value > rule["maximum"]:\n', "        if False:\n")),
    ("list items unchecked against their schema in the config",
     edit("daw/scripts/daw_config.py",
          '    if isinstance(value, list) and "items" in rule:\n', "    if False:\n")),
    ("a second organization file moves a `fixed` key",
     edit("daw/scripts/daw_config.py",
          '    if how == "fixed":\n        refuse(', '    if False:\n        refuse(')),
    ("a lower level raises a `lower` number",
     edit("daw/scripts/daw_config.py",
          '    elif how == "lower" and value > before:\n', "    elif False:\n")),
    ("a lower level lowers a `higher` number",
     edit("daw/scripts/daw_config.py",
          '    elif how == "higher" and value < before:\n', "    elif False:\n")),
    ("a lower level adds to a `subset` list",
     edit("daw/scripts/daw_config.py",
          "        if extra:\n", "        if False:\n")),
    ("a lower level drops from a `superset` list",
     edit("daw/scripts/daw_config.py",
          "        if missing:\n            refuse(", "        if False:\n            refuse(")),
    ("a lower level loosens a `stricter-enum` value",
     edit("daw/scripts/daw_config.py",
          "        if order.index(value) < order.index(before):\n", "        if False:\n")),
    ("an `allowed-in` value outside the organization's list is read",
     edit("daw/scripts/daw_config.py",
          "    if outside:\n", "    if False:\n")),
    ("an unknown level is resolved as if it were one",
     edit("daw/scripts/daw_config.py",
          "        if level not in LEVELS:\n", "        if False:\n")),
    ("a file that breaks the schema is resolved",
     edit("daw/scripts/daw_config.py",
          '        if errors:\n            raise Invalid("%s: %s" % (path',
          '        if False:\n            raise Invalid("%s: %s" % (path')),
    ("a level sets a key its x-daw-levels leaves out",
     edit("daw/scripts/daw_config.py",
          "            if level not in allowed:\n", "            if False:\n")),
    ("a symlinked config file is read as settings",
     edit("daw/scripts/daw_config.py",
          "    if os.path.islink(path) or not os.path.isfile(path):\n"
          "        raise Invalid(\"%s is not a regular file\" % label)\n", "")),
    ("a flat version 1 file is refused as if it nested",
     edit("daw/scripts/daw_config.py",
          "        if isinstance(data[key], dict):\n            raise Invalid(\"line %d: `%s` has no value of its own",
          "        if True:\n            raise Invalid(\"line %d: `%s` has no value of its own")),
    ("daw config show reports every value as the schema's default",
     edit("daw/scripts/daw_config.py",
          '"level": origin[dotted]}', '"level": "default"}')),
    ("a broken user file is not named in the refusal",
     edit("daw/scripts/daw_config.py",
          '            raise Invalid("%s (the user level): %s" % (user, why))\n',
          "            raise\n")),
    ("/daw-init writes the retired spec-format into .daw/config.yml again",
     edit("daw/scripts/daw_init.py",
          '    return HEADER + "version: 1\\n"\n',
          '    return HEADER + "version: 1\\nspec-format: daw\\n"\n')),
    ("/daw-init writes into an openspec/ folder that is already there",
     edit("daw/scripts/daw_init.py",
          "    if os.path.lexists(base):\n        return []\n",
          "    if False:\n        return []\n")),
    ("a FIX fix-plan of a ticket with what: openspec must name an OpenSpec change again",
     edit("daw/scripts/validate_spec.py",
          "    elif ((what_version == daw_receipt.WHAT_OPENSPEC and not is_fix) or fix_change\n",
          "    elif ((what_version == daw_receipt.WHAT_OPENSPEC) or fix_change\n")),
    ("a spec may copy the OpenSpec change's requirements again",
     edit("daw/scripts/validate_spec.py",
          '    if heads:\n        fail("F-SPEC-OS-02"', '    if False:\n        fail("F-SPEC-OS-02"')),
    ("the spec's receipt stops sealing the OpenSpec change it names",
     edit("daw/scripts/validate_spec.py",
          "        sealed = daw_receipt.sealed_text(args.spec, text)\n",
          "        sealed = text\n")),
    ("an OpenSpec change edited after its spec was approved keeps the approval",
     edit("daw/scripts/validate-transition.py",
          '                            sealer=_spec_sealed)',
          '                            sealer=None)')),
    ("a state with no `what` unseals an approved OpenSpec change",
     edit("daw/scripts/validate-transition.py",
          "        return daw_receipt.sealed_text(path, text, root), None\n",
          "        if daw_receipt.ticket_what(root) is None:\n"
          "            return text, None\n"
          "        return daw_receipt.sealed_text(path, text, root), None\n")),
    # ── #101: OpenSpec is the only format for a new ticket's what ────────────
    # One fault per branch the retirement removed, each killed by
    # tests/test_retire_spec_format.py if the branch comes back.
    ("#101: a PRD on disk wins at the define gate again for a ticket with what: openspec",
     edit("daw/scripts/validate-transition.py",
          '    new_ticket = what == "openspec" and (rules or "FEATURE") == "FEATURE"\n',
          '    new_ticket = False\n')),
    ("#101: the OpenSpec bridge is skipped again for a FEATURE with what: openspec",
     edit("daw/scripts/validate_spec.py",
          "    elif ((what_version == daw_receipt.WHAT_OPENSPEC and not is_fix) or fix_change\n",
          "    elif ((False and not is_fix) or fix_change\n")),
    ("#101: transition.py stops recording what: openspec on the edge out of CLASSIFY",
     edit("daw/scripts/transition.py",
          '        if from_phase == "CLASSIFY":\n            new_state["what"] = "openspec"\n',
          '        if from_phase == "CLASSIFY":\n            pass\n')),
    ("#101: the hook lets `what` be removed or changed mid-ticket",
     edit("daw/scripts/validate-transition.py",
          '    old_what = old_state.get("what")\n    if old_what == raw_new:\n        return\n',
          '    old_what = old_state.get("what")\n    if True:\n        return\n')),
    ("#101: the edge out of CLASSIFY may leave with no `what`",
     edit("daw/scripts/validate-transition.py",
          '    if new_state.get("what") == "openspec" or not new_state.get("ticket"):\n        return None\n    return ("leaving CLASSIFY needs the ticket',
          '    return None\n    return ("leaving CLASSIFY needs the ticket')),
    ("#101: the hook lets a Write leave CLASSIFY with no `what`",
     edit("daw/scripts/validate-transition.py",
          "            reason = what_missing(root, old_state, new_state)\n",
          "            reason = None\n")),
    ("#101: install.sh leaves the legacy PRD page out of .daw/",
     edit("install.sh",
          "rsync -a --exclude 'skills/' --exclude 'agents/' --exclude '__pycache__/' \\\n",
          "rsync -a --exclude 'skills/' --exclude 'agents/' --exclude '__pycache__/' --exclude 'LEGACY-PRD.md' \\\n")),
    ("#101: a config that still sets spec-format is refused instead of warned about",
     edit("daw/scripts/daw_config.py",
          "    _drop_retired(data, label)\n", "")),
    ("#101: a config record written before spec-format retired is refused as tampered",
     edit("daw/scripts/daw_config.py",
          "    return {k: v for k, v in recorded.items() if k not in RETIRED}\n",
          "    return recorded\n")),
    ("#101: what_of reads a PRD for a `what: openspec` ticket with no change",
     edit("daw/scripts/daw_change.py",
          "    if daw_receipt.ticket_what(root) == daw_receipt.WHAT_OPENSPEC:\n"
          "        # Its change is its only what",
          "    if False:\n        # Its change is its only what")),
    ("#101: the ticket's `what` is read from the legacy file, not where its state is",
     edit("daw/scripts/daw_receipt.py",
          "        path = daw_state.state_path(repo)\n",
          "        path = daw_state.legacy_path(repo)\n")),
    ("#101: the PRD template is back in an installed skill",
     edit("skills/daw-create-prd/SKILL.md",
          "## OpenSpec Change Templates\n",
          "## PRD Template\n\n```markdown\n# PRD {ticket}: [Title]\n\n| PRD loops | 0 |\n```\n\n"
          "## OpenSpec Change Templates\n")),
    ("a spec that names no OpenSpec change stops hashing to today's receipt",
     edit("daw/scripts/daw_receipt.py",
          "    if change is None:\n        return text\n",
          "    if change is None:\n        return text + \"\\0\"\n")),
    ("a symlink inside an OpenSpec change is skipped by the seal again",
     edit("daw/scripts/daw_receipt.py",
          '            if os.path.islink(p):\n'
          '                raise SealError("%s is a symlink, which no receipt seals" % relp)\n',
          '            if os.path.islink(p):\n                continue\n')),
    ("a plugin install's boot goes silent once .daw/ holds only config.yml",
     edit("adapters/gemini/hooks/session-start.sh",
          'if [ ! -f "$DAW/scripts/session-boot.py" ] && [ -n "$PLUGIN_ROOT" ]',
          'if [ ! -d "$DAW" ] && [ -n "$PLUGIN_ROOT" ]')),
    ("a plugin install's compaction reminder goes silent once .daw/ holds only config.yml",
     edit("adapters/copilot/scripts/pre-compact.sh",
          'if [ ! -f "$DAW/scripts/session-boot.py" ] && [ -n "$PLUGIN_ROOT" ]',
          'if [ ! -d "$DAW" ] && [ -n "$PLUGIN_ROOT" ]')),
    ("the project's settings can be rewritten while a ticket runs",
     edit("daw/scripts/validate-transition.py",
          "    if rel == PROJECT_CONFIG:\n        if phase == IDLE:\n            return None\n",
          "    if rel == PROJECT_CONFIG:\n        if True:\n            return None\n")),

    # ── Upgrading an existing install ────────────────────────────────────────
    ("a stale activation block is called current and left to rot",
     edit("scripts/install_target.py",
          "            elif existing[start:end + len(end_marker)].strip() == snippet.strip():",
          "            elif True:")),
    ("the block upgrade swallows whatever came after it in the user's file",
     edit("scripts/install_target.py",
          "                             + existing[end + len(end_marker):])",
          "                             + existing[len(existing):])")),

    # Was "AGENTS.md never gets the block". After the refactor that put the
    # instructions in AGENTS.md always, that defect is what mutation 78 injects —
    # keeping both would inflate the count while measuring one thing twice. So
    # this one moved to the mirror: the tool's own file never gets its pointer,
    # which leaves Claude and Gemini importing nothing at all.
    ("Claude and Gemini stop getting the pointer that imports the method",
     edit("scripts/install_target.py",
          '    if recipe.get("context_file", "AGENTS.md") != "AGENTS.md":',
          "    if False:")),

    ("the installer stops noticing that this repo already has DAW",
     edit("install.sh", 'INSTALLED="$(python3 - "$TARGET" "$SELF" <<\'PY\' 2>/dev/null || true',
          'INSTALLED=""; true "$(python3 - "$TARGET" "$SELF" <<\'PY\' 2>/dev/null || true')),
    ("an installed tool left out of the run is passed over in silence",
     edit("install.sh", 'case " $TARGETS " in *" $inst "*) ;; *) SKIPPED="$SKIPPED $inst" ;; esac',
          'case " $TARGETS " in *) ;; esac')),

    ("a pre-existing AGENTS.md with no ## Stack is congratulated instead of reported",
     edit("install.sh",
          '    grep -qF "$h" "$TARGET/AGENTS.md" || MISSING="$MISSING|$h"',
          '    grep -qF "$h" "$TARGET/AGENTS.md" || true')),
    # Renaming the section heading was the first attempt and proved nothing: the
    # table stayed, so the skill still knew every heading. The defect is the
    # skill losing one — a section the method reads that nothing checks for.
    ("the skill forgets a heading the method reads",
     edit("skills/daw-context-check/SKILL.md",
          "| `## Architecture conventions` |", "| `## Arquitectura` |")),

    ("Gemini goes back to a block that never names AGENTS.md",
     json_edit("adapters/gemini/adapter.json", lambda d: d.pop("snippet", None))),
    ("the AGENTS.md guide disappears while the README sends people to it",
     delete("docs/AGENTS-MD.md")),

    ("the instructions go back to living in each tool's own file",
     edit("scripts/install_target.py",
          '    blocks = [(os.path.join(args.self, "daw", "activation.snippet.md"), "AGENTS.md")]',
          "    blocks = []")),
    ("Claude's pointer loses the import that brings the project context in",
     edit("adapters/claude/CLAUDE.snippet.md", "@AGENTS.md\n", "")),
    ("Gemini's orchestrator import moves behind a nested hop its docs never promised",
     edit("adapters/gemini/GEMINI.snippet.md", "@.daw/orchestrator.md\n", "")),

    # ── The uninstaller ──────────────────────────────────────────────────────
    ("the uninstaller reads skill paths as repo paths and silently skips them all",
     edit("scripts/uninstall_repo.py",
          '        rel = resolve(key, os.path.abspath(args.self))',
          '        rel = key.split(":", 1)[1] if ":" in key else key')),
    ("it removes a whole tool directory instead of the files it installed",
     edit("scripts/uninstall_repo.py", 'METHOD = (".daw",)',
          'METHOD = (".daw", ".claude", ".gemini")')),
    ("it takes docs/ with it",
     edit("scripts/uninstall_repo.py", 'RUNTIME = (".daw-state.json"',
          'RUNTIME = ("docs", ".daw-state.json"')),
    ("DAW's hooks stay wired to scripts it just deleted",
     edit("scripts/uninstall_repo.py",
          "        for event in list(dst.get(key, {})):", "        for event in []:")),
    ("--plan starts deleting things before you have approved it",
     edit("scripts/uninstall_repo.py", "    act = not args.plan", "    act = True")),

    ("impatience can be read as PRD approval again",
     edit("daw/rules/define.instructions.md",
          "> **Impatience is not approval.**", "> **A note on pace.**")),

    # First attempt turned "**stamped" into "**not stamped", which the check
    # happily matched — "not stamped with" contains "stamped with". The defect
    # that actually shipped was the instruction being ABSENT, so that is what
    # this injects.
    ("CLASSIFY appends its entry without being told to stamp the ticket",
     edit("daw/rules/classify.instructions.md",
          "(or → FREE), **stamped\n     with `ticket` and `tier`** "
          "(see `.daw/rules/state.instructions.md`). This is the first entry\n"
          "     that can carry a ticket — the one before it left IDLE, where there was none yet.",
          "(or → FREE).")),
    ("a phase appends to history without being told what to stamp on the entry",
     edit("daw/rules/verify.instructions.md",
          "transition VERIFY \u2192 CLOSEOUT, **stamped with `ticket` and `tier`** "
          "(see `.daw/rules/state.instructions.md`)",
          "transition VERIFY \u2192 CLOSEOUT")),

    # ── What a gate rests on ─────────────────────────────────────────────────
    ("the receipt is asked for by the helper again, and not by the hook",
     edit("daw/scripts/validate-transition.py",
          "        reason = gate_evidence_missing(root, new_state, sorted(set(owed)))\n"
          "        if reason:\n"
          "            return reason",
          "        reason = None")),
    ("the shell can still set a gate that owes evidence",
     edit("daw/scripts/validate-transition.py",
          "        reason = gate_evidence_missing(daw_state.root_of(state_path),\n"
          "                                       disk_state, sorted(set(owed)))\n"
          "        if reason:\n"
          "            raise Block(reason)",
          "        pass")),
    ("the receipt stops naming the PRD's current bytes, and attests to a rewrite",
     edit("daw/scripts/validate-transition.py",
          'marker = os.path.join(_receipts_dir(root, ticket), "%s-validated-%s" % (receipt, digest))',
          'sess = _receipts_dir(root, ticket)\n'
          '    marker = next((os.path.join(sess, f) for f in\n'
          '                   (sorted(os.listdir(sess)) if os.path.isdir(sess) else [])\n'
          '                   if f.startswith(receipt + "-validated-")), "")')),
    ("the commit gate goes back to taking the model's word",
     # One key, never its neighbours: this table grows every time a gate earns
     # evidence, and an anchor that includes the next entry breaks on the growth
     # it is supposed to be indifferent to.
     edit("daw/scripts/validate-transition.py",
          '"commit": _commit_evidence_missing,',
          '"_commit": _commit_evidence_missing,')),
    ("an untracked build directory starts blocking the closeout",
     edit("daw/scripts/validate-transition.py",
          'dirty = ask.git(root, "status", "--porcelain", "--untracked-files=no", timeout=10).out',
          'dirty = ask.git(root, "status", "--porcelain", timeout=10).out')),
    # Anchored on the row's identity \u2014 the tool and the install path \u2014 and not on
    # its date or its verdicts. Pinning the whole row meant recording a run broke
    # the mutation that guards the record, which is a mutation that goes stale
    # every time the thing it protects is used as intended.
    ("the README claims a tool passed acceptance that the record does not",
     edit("scripts/acceptance.md",
          "| Claude Code | drop-in |",
          "| Claude Code | drop-in | \u2014 | \u2014 | \u2014 | \u2014 | \u2014 | \u2014 | \u2014 |\n"
          "| Claude Code (shadowed by the mutation) | drop-in |")),
    ("a tool the record has driven live is still called unverified in the wild",
     edit("README.md",
          "- **Codex CLI, Cursor, Gemini CLI** \u2014 each adapter is driven through its own",
          "- **Codex CLI, Cursor, Gemini CLI, OpenCode** \u2014 each adapter is driven through its own")),
    ("a tool nobody has ever driven stops being named as one",
     edit("README.md",
          "- **Codex CLI, Cursor, Gemini CLI** \u2014 each adapter is driven through its own",
          "- **Codex CLI, Gemini CLI** \u2014 each adapter is driven through its own")),

    # ── The shell bypass ─────────────────────────────────────────────────────
    ("nothing notices source written through a shell in a no-source phase",
     edit("daw/scripts/hook-gate.py",
          "                note = vt.source_changed_in_no_source_phase(args.repo, phase)",
          "                note = None")),
    ("the report becomes a refusal, blocking your own editing in another terminal",
     edit("daw/scripts/hook-gate.py",
          '                    notice_post(args.dialect, f"DAW notices: {note}")',
          "                    deny(args.dialect, note)")),
    ("--block starts riding edges, hiding a state change inside a transition",
     edit("daw/scripts/transition.py",
          "    if block_given and args.to:",
          "    if block_given and args.to and False:")),
    ("any floor passes as the method default, 90 included",
     edit("daw/scripts/validate_tests.py",
          "        if floor == 80.0:",
          "        if True:")),
    ("the method default's honest wording starts being refused",
     edit("daw/scripts/validate_tests.py",
          "        if floor == 80.0:",
          "        if floor == 81.0:")),
    ("copilot's partial commit gate disappears and -m commits sail through again",
     edit("daw/scripts/hook-gate.py",
          '    if args.mode == "pre" and args.dialect == "copilot":',
          '    if False and args.dialect == "copilot":')),
    ("a copilot merge stops waiting for its proposal on disk",
     edit("daw/scripts/hook-gate.py",
          "                reason = merge_verdict(args.repo, _cmd, require_seal=False)",
          "                reason = None")),
    ("copilot's model omission stops being a decision on file",
     json_edit("adapters/copilot/adapter.json", lambda d: d["agents"].pop("_model_note"))),
    ("claude's agent model becomes a literal the source cannot correct",
     edit("adapters/claude/adapter.json",
          '"model": "{model}"',
          '"model": "inherit"')),
    ("the go-back gate disappears from the sanctioned helper",
     edit("daw/scripts/transition.py",
          "        _reason = vt.goback_gate(_root, old_state, new_state, graph)",
          "        _reason = None")),
    ("the classify edge stops asking for its context check",
     edit("daw/scripts/validate-transition.py",
          '    if entry.get("from") != "CLASSIFY" or entry.get("to") != "DEFINE":',
          "    if True:")),
    ("the context-check gate disappears from the sanctioned helper",
     edit("daw/scripts/transition.py",
          "        _reason = (vt.context_check_missing(_root, old_state, new_state)\n"
          "                   or vt.impact_receipt_missing(_root, old_state, new_state)\n"
          "                   or vt.decisions_record_missing(_root, old_state, new_state)\n"
          "                   or vt.family_split_pause_missing(_root, old_state, new_state))",
          "        _reason = (vt.impact_receipt_missing(_root, old_state, new_state)\n"
          "                   or vt.decisions_record_missing(_root, old_state, new_state)\n"
          "                   or vt.family_split_pause_missing(_root, old_state, new_state))")),
    ("the context-check gate disappears from the hook's pre path",
     edit("daw/scripts/validate-transition.py",
          "            reason = context_check_missing(root, old_state, new_state)",
          "            reason = None")),
    ("CODE closes without its decisions record again",
     edit("daw/scripts/validate-transition.py",
          '    if entry.get("from") != "CODE" or entry.get("to") not in ("VERIFY", "CLOSEOUT"):',
          "    if True:")),
    ("the decisions gate disappears from the sanctioned helper",
     edit("daw/scripts/transition.py",
          "        _reason = (vt.context_check_missing(_root, old_state, new_state)\n"
          "                   or vt.impact_receipt_missing(_root, old_state, new_state)\n"
          "                   or vt.decisions_record_missing(_root, old_state, new_state)\n"
          "                   or vt.family_split_pause_missing(_root, old_state, new_state))",
          "        _reason = (vt.context_check_missing(_root, old_state, new_state)\n"
          "                   or vt.impact_receipt_missing(_root, old_state, new_state)\n"
          "                   or vt.family_split_pause_missing(_root, old_state, new_state))")),
    ("the decisions gate disappears from the hook's pre path",
     edit("daw/scripts/validate-transition.py",
          "            reason = decisions_record_missing(root, old_state, new_state)",
          "            reason = None")),
    ("the block marker stops spending its reviews",
     edit("daw/scripts/validate-transition.py",
          "    if new_block == old_block:\n        return None",
          "    if True:\n        return None")),
    ("the review gate disappears from the helper's --block path",
     edit("daw/scripts/transition.py",
          "            _reason = vt.block_review_missing(\n"
          "                daw_state.root_of(args.state),\n"
          "                old_state.get(\"block\"), block_val)",
          "            _reason = None")),
    ("the review gate disappears from the hook's pre path",
     edit("daw/scripts/validate-transition.py",
          '            reason = block_review_missing(root, old_state.get("block"),\n'
          '                                          new_state.get("block"))',
          "            reason = None")),
    ("the shell-write notice stops being journalled",
     edit("daw/scripts/hook-gate.py",
          "                    vt.record_notice(args.state, note)",
          "                    pass")),
    ("the notice record itself goes nowhere",
     edit("daw/scripts/validate-transition.py",
          '        _journal_append(state_path, [{"record": "notice", "note": note}])',
          "        pass")),
    ("an unchanged finding floods the journal again",
     edit("daw/scripts/validate-transition.py",
          '                if entry.get("note") == note:\n                    return',
          "                if False:\n                    return")),
    ("the landed write goes back to landing silently",
     edit("daw/scripts/transition.py",
          "        print(_status_box(state, vt, graph, root), file=sys.stderr)",
          "        pass")),
    ("a sub-PRD renumbering its index's criteria stops being refused",
     edit("daw/scripts/validate_prd.py",
          "            if renumbered:",
          "            if False:")),
    ("the family index gets its gate taken away",
     edit("daw/scripts/validate-transition.py",
          '    rel = os.path.relpath(target, root).replace(os.sep, "/")\n'
          '    if not (rel.startswith("docs/daw/prd/") and rel.endswith(".md")):\n'
          "        return None",
          '    rel = os.path.relpath(target, root).replace(os.sep, "/")\n'
          "    if True:\n"
          "        return None")),
    ("the family gate disappears from the hook's pre path",
     edit("daw/scripts/validate-transition.py",
          "        reason = family_index_write_denied(target, root, tool_name, tool_input)",
          "        reason = None")),
    ("a claim event stops owing its receipt",
     edit("daw/scripts/validate-transition.py",
          "    if not blessed and state_path:",
          "    if False:")),
    ("a dropped row stops needing its reason",
     edit("daw/scripts/validate-transition.py",
          '        status_ok = bool(drop or unver\n'
          '                         or status in ("active", "pending", "done"))',
          '        status_ok = bool(drop or unver\n'
          '                         or status in ("active", "pending", "done", "dropped"))')),
    ("the impact gate vanishes from the family's classify edge",
     edit("daw/scripts/validate-transition.py",
          '    if not re.search(r"^##\\s+Repo family\\s*$", agents, re.MULTILINE | re.IGNORECASE):',
          "    if True:")),
    ("an impact verdict edited after validation keeps its dead receipt",
     edit("daw/scripts/validate-transition.py",
          '    if not any(os.path.exists(os.path.join(where, receipt)) for where in (',
          "    if False and not any(os.path.exists(os.path.join(where, receipt)) for where in (")),
    ("dependencies become satisfied by the index's word",
     edit("daw/scripts/family_next.py",
          '        blockers = [d for d in r["deps"] if not merged.get(short(d))]',
          "        blockers = []")),
    ("the stale index stops outranking the walk",
     edit("daw/scripts/family_next.py",
          "    if stale:",
          "    if False:")),
    ("a blocked child rides the parallel set",
     edit("daw/scripts/family_next.py",
          "        if all(merged.get(d2) for d2 in deps_short):",
          "        if True:")),
    ("a merged child is launched again by the parallel set",
     edit("daw/scripts/family_next.py",
          '        if merged.get(r["repo"].rsplit("/", 1)[-1]):',
          "        if False:")),
    ("the list stops reading each tree's own state",
     edit("daw/scripts/ticket_worktree.py",
          '            ticket = st.get("ticket") or "—"',
          '            ticket = "—"')),
    ("the parallel offer quietly vanishes",
     edit("daw/scripts/family_next.py",
          "    if len(listos) < 2:",
          "    if True:")),
    ("the ticket string escapes into the filesystem",
     edit("daw/scripts/ticket_worktree.py",
          '    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ticket or ""))',
          "    return True")),
    ("a vanished-by-hand worktree still reads as open",
     edit("daw/scripts/ticket_worktree.py",
          "        if os.path.isdir(path):",
          "        if True:")),
    ("a gh failure reads as none merged",
     edit("daw/scripts/forge.py",
          '                         "--json", "number,headRefName,state" + more], cwd, MERGED_TIMEOUT)\n'
          '    if err:\n'
          '        return _say(why, err)\n',
          '                         "--json", "number,headRefName,state" + more], cwd, MERGED_TIMEOUT)\n'
          '    if err:\n'
          '        return []\n')),
    ("non-JSON output raises again",
     edit("daw/scripts/forge.py",
          '    try:\n'
          '        prs = json.loads(out or "[]")\n'
          '    except ValueError:\n'
          '        return _say(why, "gh answered something that is not JSON.")\n',
          '    prs = json.loads(out or "[]")\n')),
    ("a failed question at close reads as none merged",
     edit("daw/scripts/ticket_worktree.py",
          "        if forge_err:\n"
          "            return _fail(_fip._unasked(slug, ticket, forge_err))\n",
          "")),
    ("a failed question in the walk reads as sin merge",
     edit("daw/scripts/family_next.py",
          "        if forge_err:\n"
          "            # A failed question",
          "        if False:\n"
          "            # A failed question")),
    # #107: the multirepo index becomes the ticket record's table of parts.
    ("a split's rows may be names that are not slugs",
     edit("daw/scripts/daw_tickets.py",
          '    why = slug_problem(part["repo"])\n'
          "    if why:\n"
          '        raise Invalid("%s: %s" % (at, why))\n',
          "")),
    ("a slug segment may start with `-`",
     edit("daw/scripts/daw_tickets.py",
          '_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")',
          '_SEGMENT = re.compile(r"^[A-Za-z0-9-][A-Za-z0-9._-]*$")')),
    ("a slug segment may start with `_`, which the forge refuses",
     edit("daw/scripts/daw_tickets.py",
          '_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")',
          '_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")')),
    ("a slug may have four segments",
     edit("daw/scripts/daw_tickets.py",
          "    if len(segs) not in (2, 3) or len(name) > 200:",
          "    if len(segs) < 2 or len(name) > 200:")),
    ("a dependency cycle is written into the record",
     edit("daw/scripts/daw_tickets.py",
          "    cycle = _cycle(parts)\n",
          "    cycle = None\n")),
    ("daw split rewrites a record already split",
     edit("daw/scripts/daw_split.py",
          "        if daw_tickets.is_split(rec):\n"
          '            raise Failed("%s is already split',
          "        if False:\n"
          '            raise Failed("%s is already split')),
    ("daw part writes done with no merged pull request",
     edit("daw/scripts/daw_tickets.py",
          "    if pr is None:\n"
          '        raise Failed("`done` is refused: no merged',
          "    if False:\n"
          '        raise Failed("`done` is refused: no merged')),
    ("daw part reads a forge that cannot be asked as a merge",
     edit("daw/scripts/daw_tickets.py",
          "    if pr is forge.NO_VERDICT:\n"
          '        raise Failed("`done` is refused, no verdict',
          "    if False:\n"
          '        raise Failed("`done` is refused, no verdict')),
    ("daw part gives up on a push that lost a race",
     edit("daw/scripts/daw_tickets.py",
          '        if last != "moved":\n'
          "            break\n"
          '    raise Failed("the record could not be pushed',
          "        break\n"
          '    raise Failed("the record could not be pushed')),
    ("daw part sets a done part back to pending",
     edit("daw/scripts/daw_tickets.py",
          '        if rows[0]["status"] == "done" and status in ("pending", "active"):',
          "        if False:")),
    ("daw part on a legacy initiative writes the record",
     edit("daw/scripts/daw_tickets.py",
          "        if not is_split(rec) and legacy_index(root, ticket):",
          "        if False:")),
    ("Azure DevOps counts a completed pull request that did not merge",
     edit("daw/scripts/forge.py",
          '        if norm["state"] == "MERGED" and _names(ticket, norm["head"]):',
          '        if norm["state"] in ("MERGED", None) and _names(ticket, norm["head"]):')),
    ("az's answer of the wrong shape reads as none merged",
     edit("daw/scripts/forge.py",
          "        if norm is None:\n"
          '            yield _say(why, "az answered a pull request of a shape it should not."), None\n'
          "            return\n"
          '        if norm["state"] == "MERGED"',
          "        if norm is None:\n"
          "            continue\n"
          '        if norm["state"] == "MERGED"')),
    ("the split's pause takes a record with no split as its proof",
     edit("daw/scripts/validate-transition.py",
          '        return daw_tickets.is_split(daw_tickets.load(root, ticket))\n',
          '        return daw_tickets.load(root, ticket) is not None\n')),
    ("the family walk reads a forge with no verdict as a merge",
     edit("daw/scripts/family_next.py",
          "        if pr is forge.NO_VERDICT:\n"
          '            # A failed question is not "not merged"',
          "        if False:\n"
          '            # A failed question is not "not merged"')),
    ("the family walk ignores the record and reads only the index",
     edit("daw/scripts/family_next.py",
          "    if daw_tickets.is_split(rec):\n"
          "        return walk_record(",
          "    if False:\n"
          "        return walk_record(")),
    ("verify passes a done part with no merge",
     edit("daw/scripts/daw_verify.py",
          "    elif pr is None:\n"
          '        run.add("V6-family", FAIL',
          "    elif False:\n"
          '        run.add("V6-family", FAIL')),
    ("verify passes a done part when the forge cannot be asked",
     edit("daw/scripts/daw_verify.py",
          "    if pr is forge.NO_VERDICT:\n"
          '        run.add("V6-family", NO_VERDICT',
          "    if False:\n"
          '        run.add("V6-family", NO_VERDICT')),
    ("verify reads a family member with no workspace clone as no verdict",
     edit("daw/scripts/daw_verify.py",
          "    except daw_tickets.NoClone as why:\n",
          "    except daw_tickets.Invalid as why:\n")),
    ("verify passes a family section it cannot read",
     edit("daw/scripts/daw_verify.py",
          'return None, (NO_VERDICT, "the registry cannot be named: %s" % why)',
          'return None, (PASS, "the registry cannot be named: %s" % why)')),
    ("verify passes a registry that cannot be fetched",
     edit("daw/scripts/daw_verify.py",
          "        return None, (NO_VERDICT, str(why))\n",
          "        return None, (PASS, str(why))\n")),
    ("the forge question forgets the row's own ticket",
     edit("daw/scripts/family_index_pr.py",
          "        pr, forge_err = _merged_child_pr(child_slug, row_ticket)",
          "        pr, forge_err = _merged_child_pr(child_slug, ticket)")),
    ("no AGENTS.md reads as an outage",
     edit("daw/scripts/family_catalog.py",
          '            if there is not None and there.asked:\n',
          '            if False:\n')),
    ("a near-miss ticket satisfies the done-law",
     edit("daw/scripts/daw_branch.py",
          '    return seg == t or seg.startswith(t + "-")',
          "    return t in seg")),
    ("the row edit grabs whichever row merely contains the name",
     edit("daw/scripts/family_index_pr.py",
          '        r"^(\\|\\s*`?(?:[A-Za-z0-9._-]+/)?%s`?\\s*\\|[^\\n]*\\|)\\s*[^|\\n]*\\|\\s*$"',
          '        r"^(\\|\\s*\\S*%s\\s*\\|[^\\n]*\\|)\\s*[^|\\n]*\\|\\s*$"')),
    ("consumes reads whichever column mentions consume",
     edit("daw/scripts/family_catalog.py",
          '                    if h == k or re.search(r"(?:^|\\s)%s(?:$|\\s)" % re.escape(k), h):',
          "                    if k in h:")),
    ("the receipt falls wherever the validator was invoked",
     edit("daw/scripts/daw_receipt.py",
          '    for marker in (os.sep + "docs" + os.sep, os.sep + ".daw-work" + os.sep):',
          '    for marker in (os.sep + "docs" + os.sep,):')),
    ("the leash stops reading the diff",
     edit("daw/scripts/family_index_pr.py",
          "    outside = sorted(p for p in files if not ALLOWED.match(p))",
          "    outside = []")),
    ("the leash's refusal stops naming the offender",
     edit("daw/scripts/family_index_pr.py",
          '                "human merge, always." % (pr, ", ".join(outside)))',
          '                "human merge, always." % (pr, ""))')),
    ("a row says done on anyone's word",
     edit("daw/scripts/family_index_pr.py",
          '    if status.strip().lower() == "done":',
          "    if False:")),
    ("a dirty worktree is removed anyway, work and all",
     edit("daw/scripts/ticket_worktree.py",
          '    if not status.yes or status.line:\n',
          '    if False:\n')),
    ("a worktree closes on anyone's word",
     edit("daw/scripts/ticket_worktree.py",
          "        if pr is None:",
          "        if False:")),
    ("the close refusal stops teaching the law",
     edit("daw/scripts/ticket_worktree.py",
          '            return _fail("no MERGED pull request names %s at the forge — a worktree "\n'
          '                         "does not close on anyone\'s word. If the work is being "\n'
          '                         "abandoned, say so: `close --ticket %s --drop \\"<why>\\"`."\n'
          '                         % (ticket, ticket))',
          '            return _fail("refused (%s %s)" % (ticket, ticket))')),
    ("the removal is announced but never performed",
     edit("daw/scripts/ticket_worktree.py",
          '    removed = ask.git(top, "worktree", "remove", path, act=True, timeout=120)\n',
          '    removed = ask.git(top, "worktree", "list", act=True, timeout=120)\n')),
    ("the new worktree starts where the standing tree stands",
     edit("daw/scripts/ticket_worktree.py",
          '"worktree", "add", "--detach", path, ref, act=True, timeout=300)',
          '"worktree", "add", "--detach", path, act=True, timeout=300)')),
    ("the index stops checking the map",
     edit("daw/scripts/validate_prd.py",
          '        mapa_path = daw_receipt.find_family_map(args.prd)',
          "        mapa_path = None")),
    ("a dependency on a repo outside the table stops being an error",
     edit("daw/scripts/validate_prd.py",
          "                if dep not in listed:",
          "                if False:")),
    ("the multirepo index stops being judged as one",
     edit("daw/scripts/validate_prd.py",
          '    if (re.search(r"^\\|\\s*Status\\s*\\|\\s*Multirepo", text, re.MULTILINE | re.IGNORECASE)\n',
          "    if (False\n")),
    ("an unreachable repo vanishes from the sweep's account",
     edit("daw/scripts/family_catalog.py",
          '                unreachable.append((name, sha if there is None else str(there.failure)))\n',
          '                pass\n')),
    ("a repo with no family reads as family material",
     edit("daw/scripts/family_catalog.py",
          '        if not fields or "workspace" not in fields:',
          "        if False:")),
    ("a standalone repo vanishes from the sweep's account",
     edit("daw/scripts/family_catalog.py",
          "            standalone.append(name)",
          "            pass")),
    ("the auditor's closing tally quietly disappears",
     edit("agents/daw-arch-auditor.md",
          "HALLAZGOS: <N> — lista completa",
          "HALLAZGOS")),
    ("a departure vanishes from the catalog silently",
     edit("daw/scripts/family_catalog.py",
          '                gone.append((name, "no longer declares this family"))',
          "                pass")),
    ("the regenerated catalog eats the prose outside its markers",
     edit("daw/scripts/family_catalog.py",
          "    if BEGIN in current:\n"
          "        head = current.split(BEGIN, 1)[0]\n"
          '        tail = current.split(END, 1)[1] if END in current else "\\n"\n'
          "        new_text = head + block + tail",
          "    if BEGIN in current:\n"
          '        new_text = block + "\\n"')),
    ("an unchanged family rewrites the catalog anyway",
     edit("daw/scripts/family_catalog.py",
          "    if strip_stamp(current) == strip_stamp(new_text):\n"
          '        print("family_catalog: no changes — %d repo(s), catalog already current." % len(rows))',
          "    if False:\n"
          '        print("family_catalog: no changes — %d repo(s), catalog already current." % len(rows))')),
    ("--check calls a stale catalog fresh",
     edit("daw/scripts/family_catalog.py",
          "        if strip_stamp(current) == strip_stamp(new_text):\n"
          '            print("family_catalog: fresh — every row matches its repo\'s AGENTS.md.")',
          "        if True:\n"
          '            print("family_catalog: fresh — every row matches its repo\'s AGENTS.md.")')),
    ("the sync lands on a ticket branch again",
     edit("daw/scripts/family_catalog.py",
          '        if head not in ("", default) or mid_ticket:',
          "        if False:")),
    ("the member sync eats the rest of the AGENTS.md",
     edit("daw/scripts/family_catalog.py",
          "            new_text = text[:m.start()] + section + chr(10) + text[end:].lstrip(chr(10))",
          "            new_text = section")),
    ("a status outside the vocabulary lands unjudged",
     edit("daw/scripts/validate-transition.py",
          '        status_ok = bool(drop or unver\n'
          '                         or status in ("active", "pending", "done"))',
          "        status_ok = True")),
    ("F-PRD-12 stops judging the status vocabulary",
     edit("daw/scripts/validate_prd.py",
          '            if not r.get("status_ok", True):',
          "            if False:")),
    ("a vanished row goes back to vanishing silently",
     edit("daw/scripts/validate-transition.py",
          '            if old_row["repo"] not in new_names:',
          "            if False:")),
    ("dismissing the judge works again",
     edit("daw/scripts/validate-transition.py",
          "    if not FAMILY_MARKER.search(content):\n        if was_index:",
          "    if not FAMILY_MARKER.search(content):\n        if False:")),
    ("the multirepo pause stops spending the receipt",
     edit("daw/scripts/validate-transition.py",
          '    if "multirepo" not in action:\n'
          "        return None",
          "    if True:\n        return None")),
    ("the pause gate disappears from the sanctioned helper",
     edit("daw/scripts/transition.py",
          "        _reason = (vt.context_check_missing(_root, old_state, new_state)\n"
          "                   or vt.impact_receipt_missing(_root, old_state, new_state)\n"
          "                   or vt.decisions_record_missing(_root, old_state, new_state)\n"
          "                   or vt.family_split_pause_missing(_root, old_state, new_state))",
          "        _reason = (vt.context_check_missing(_root, old_state, new_state)\n"
          "                   or vt.impact_receipt_missing(_root, old_state, new_state)\n"
          "                   or vt.decisions_record_missing(_root, old_state, new_state))")),
    ("the pause gate disappears from the hook's pre path",
     edit("daw/scripts/validate-transition.py",
          "            reason = family_split_pause_missing(root, old_state, new_state)",
          "            reason = None")),
    ("an unaskable forge reads as merged",
     edit("daw/scripts/validate-transition.py",
          '        return ("the family index marks `%s` as done and the forge could not be asked "\n',
          '        continue\n'
          '        return ("the family index marks `%s` as done and the forge could not be asked "\n')),
    ("the state's refusal becomes a puzzle again",
     edit("daw/scripts/validate-transition.py",
          '            raise Block("Edit to the state with no old_string/new_string." + _HELPER)',
          '            raise Block("Edit to the state with no old_string/new_string.")')),
    ("the go-back gate disappears from the hook's pre path",
     edit("daw/scripts/validate-transition.py",
          "            reason = goback_gate(root, old_state, new_state, graph)",
          "            reason = None")),
    ("a question goes back without the user's turn again",
     edit("daw/scripts/validate-transition.py",
          '        if sealed == hashlib.sha256(text.strip().encode("utf-8")).hexdigest():\n'
          "            return None",
          "        if True:\n"
          "            return None")),
    ("the spec skill teaches a schema-reuse phrasing its own validator rejects",
     edit("skills/daw-create-spec/SKILL.md",
          '- Reuses `ticket` from Block 1 — no schema change; constraints as declared there: NOT NULL,\n'
          '  default "Pendiente", index on estado.',
          "- Same table as Block 1.")),
    ("the commit skill's autopilot carve-out disappears and every commit waits again",
     edit("skills/daw-commit/SKILL.md",
          "   Under `step-by-step`, **end your turn**: the file is the message, it is what will be committed, so\n"
          "   what they read and what lands are the same bytes, and the gate holds the commit until that\n"
          "   exact text was on screen before their answer. Under `autopilot`, the showing still happens and\n"
          "   the asking does not (`.daw/orchestrator.md` § Autonomy — a commit is local and reversible, not\n"
          "   one of the acts that keep their confirmation in both modes): present the message and continue\n"
          "   to step 8 in the same response. This step used to read as unconditional, and a live `autopilot`\n"
          "   run stopped at every one of its commits waiting for an \"ok\" the mode had already given —\n"
          "   `step-by-step` with different words, in the exact place the orchestrator's exemption was not.",
          "   **end your turn.** The file is the message: it is what will be committed, so what they\n"
          "   read and what lands are the same bytes.")),
    ("--block stops reaching the state and the marker silently stays stale",
     edit("daw/scripts/transition.py",
          '        updated["block"] = block_val',
          '        updated["block"] = old_state.get("block")')),
    ("a block change leaves no journal trace again",
     edit("daw/scripts/validate-transition.py",
          "            if block_now != last_block:",
          "            if False and block_now != last_block:")),
    ("an identical re-validation duplicates its journal line again",
     edit("daw/scripts/daw_receipt.py",
          "            if without_at(last) != without_at(json.loads(line)):",
          "            if True:")),
    ("a spent gate stops naming its ticket and spends every ticket's receipts",
     edit("daw/scripts/validate-transition.py",
          "            if ticket is None or entry.get(\"ticket\") in (None, ticket):",
          "            if True:")),
    ("a floor attributed to AGENTS.md stops being read back against it",
     edit("daw/scripts/validate_tests.py",
          '        agents = daw_receipt.find_upward(args.report, "AGENTS.md")',
          "        agents = None")),
    ("the verify floor stops being the project's and goes back to a constant",
     edit("daw/scripts/validate_verify.py",
          '    agents = daw_receipt.find_upward(report_path, "AGENTS.md")',
          "    return 80.0")),
    ("the notice falls back to stderr, where no tool listens",
     edit("daw/scripts/hook-gate.py",
          '    if dialect == "copilot":\n'
          '        print(json.dumps({"additionalContext": reason}))\n'
          '    elif dialect == "standard":\n'
          '        print(json.dumps({"hookSpecificOutput": {\n'
          '            "hookEventName": "PostToolUse",\n'
          '            "additionalContext": reason}}))\n'
          "    print(reason, file=sys.stderr)\n"
          "    sys.exit(0)",
          "    print(reason, file=sys.stderr)\n"
          "    sys.exit(0)")),
    ("DAW's own untracked files are reported as product source on every fresh install",
     edit("daw/scripts/validate-transition.py",
          '_NOT_PRODUCT = frozenset({".daw", ".daw-installed.json", ".git",',
          "_NOT_PRODUCT = frozenset()\n_UNUSED_NOT_PRODUCT = frozenset({")),
    ("an untracked artifact directory reads as product source again",
     edit("daw/scripts/validate-transition.py",
          '        target = resolve_in_repo(probe.rstrip("/") + ("/x" if path.endswith("/") else ""), root)',
          "        target = resolve_in_repo(probe.rstrip(\"/\"), root)")),

    # ── Compaction ───────────────────────────────────────────────────────────
    # The pipeline's quietest ending: the model keeps answering, from a summary
    # of the state machine rather than the state machine.
    ("a tool stops being told the pipeline survived its compaction",
     json_edit("adapters/gemini/settings.json", lambda d: d["hooks"].pop("PreCompress"))),
    ("the compaction event is wired to the wrong script",
     edit("adapters/cursor/hooks.json",
          '"command": ".cursor/hooks/daw/pre-compact.sh"',
          '"command": ".cursor/hooks/daw/session-start.sh"')),
    ("OpenCode stops hearing the compaction it cannot print about anyway",
     edit("adapters/opencode/plugin/daw.js", 'event?.type === "session.compacted"',
          'event?.type === "session.never-happens"')),
    # Not the opening line — the DEMAND. A reminder that fires and then lets the
    # model answer from the summary is the same outcome as no reminder, reached
    # expensively.
    ("the reminder stops forbidding an answer before the boot is redone",
     edit("daw/scripts/session-boot.py",
          '        "\\nDo NOT answer without completing these 4 steps. The state machine is re-read from "\n'
          '        "disk, never inferred from a post-compaction summary."\n',
          '        ""\n')),

    # The corrupt-state refusal orders a scratch file outside the repo. Take the
    # exit away and the order stands with nowhere to carry it out — the shape of
    # painted door this section exists to keep closed.
    ("the corrupt-state refusal orders a write it also forbids",
     edit("daw/scripts/validate-transition.py",
          "    if (all(_outside_repo(t, root) for t in targets)\n            and all(_outside_repo(lex, root) for lex in lexicals)):\n        return None\n",
          "")),
    # And the other direction: one outside path in an envelope that also names
    # the state would wave the whole event through.
    ("one path outside the repo excuses every other path in the same event",
     edit("daw/scripts/validate-transition.py",
          "    if (all(_outside_repo(t, root) for t in targets)",
          "    if (any(_outside_repo(t, root) for t in targets)")),

    ("the record's row width goes back to being pinned, and every row stops matching",
     edit("scripts/verify_install.sh", "    if len(cells) != width:", "    if len(cells) != 8:")),

    # Breaks an anchor rather than the check that reads it: a mutation that
    # merely disabled the check would leave the suite green and survive, which
    # is a mutation measuring nothing — the thing this whole file is about.
    # The preflight runs against the tree as it is, before anything is injected —
    # the only place it can run without scoring its own side effect as a kill.
    # That also puts it out of reach of a mutation: breaking an anchor inside the
    # copy is invisible now, because the copy no longer checks. So what gets
    # mutated is the CALL, and the suite asserts the call is there and is first.
    ("mutate.py stops verifying its anchors before it starts injecting",
     edit("scripts/mutate.py",
          '    if check_anchors(args.base) != 0:\n        return 1',
          '    if False:\n        return 1', last=True)),
    # The ceiling was a number in four documents and a comparison in none of
    # them, so one of the three stops that hold under `minimal` was unreachable.
    # ── Going back, and what going back costs ────────────────────────────────
    ("the status line goes back to calling the phase by the name it lost",
     edit("daw/orchestrator.md", "🏁 {TIER} · Closing out [5/5]", "🚀 {TIER} · Releasing [5/5]")),
    ("an upgraded state is accused of being forged instead of being explained",
     edit("daw/scripts/validate-transition.py",
          "        if renamed:", "        if False:")),
    ("a backward transition may keep the gates it is supposed to give up",
     edit("daw/scripts/validate-transition.py",
          "        still_held = [g for g in cleared if gates.get(g) is True]",
          "        still_held = []")),
    ("the graph stops saying what stepping back gives up",
     edit("daw/rules/transition-graph.json",
          '"clears": [\n          "define"\n        ]', '"clears": []')),
    ("CLOSEOUT takes an abandon again, and the closeout's gates are dodgeable",
     edit("daw/scripts/validate-transition.py",
          "                if not (_is_pause(entry) and paid):",
          "                if False:")),
    ("a pause at CLOSEOUT stops needing the work committed and the PR open",
     edit("daw/scripts/validate-transition.py",
          '                paid = (all(gates_before.get(g) is True for g in ("commit", "pr"))',
          "                paid = (True or all(gates_before.get(g) is True for g in ('commit', 'pr'))")),
    ("resuming at CLOSEOUT keeps the commit and the PR earned before the wait",
     edit("daw/scripts/validate-transition.py",
          '            if dst == "CLOSEOUT":\n                stale = [g for g in ("commit", "pr") if gates.get(g) is True]',
          '            if False:\n                stale = [g for g in ("commit", "pr") if gates.get(g) is True]')),
    ("the corrective loop's ceiling goes back to being a number nothing compares",
     edit("daw/scripts/validate_prd.py", "    if loops >= ceiling:", "    if False:")),
    ("the sast gate goes back to turning true on the model's say-so",
     edit("daw/scripts/validate-transition.py",
          '"sast": _sast_receipt_missing,',
          '"_sast": _sast_receipt_missing,')),
    ("a warning marker exempts a Critical from every other rule again",
     edit("daw/scripts/validate_sast.py",
          "    downgraded = [r for r, ls in lines.items()", "    downgraded = [] or [r for r, ls in lines.items()"[:0] + "    downgraded = []\n    _unused = [r for r, ls in lines.items()")),
    ("a Critical becomes suppressible again",
     edit("daw/scripts/validate_sast.py", "    if unsuppressible:", "    if False:")),
    ("a red test run earns the tests gate again",
     edit("daw/scripts/validate_tests.py", "    elif failed > 0:", "    elif False:")),
    ("two runs in one report stop being two runs",
     edit("daw/scripts/validate_tests.py", "    if dupes:", "    if False:")),
    ("a PASSED SAST validation stops leaving its receipt",
     edit("daw/scripts/validate_sast.py",
          '        print(daw_receipt.receipt_line(args.report, "sast", text, args.tier, '
          'asof=today.isoformat()))',
          "        pass")),
    ("a receipt is written and nothing records that a validator wrote it",
     edit("daw/scripts/daw_receipt.py",
          '            if without_at(last) != without_at(json.loads(line)):\n                fh.write(line + "\\n")',
          "            pass")),
    ("a receipt nobody's validator wrote opens its gate again",
     edit("daw/scripts/validate-transition.py",
          "            unwitnessed = _receipt_unwitnessed(root, os.path.basename(marker), ticket)\n"
          "            if unwitnessed:\n                return unwitnessed",
          "            unwitnessed = None\n            if unwitnessed:\n                return unwitnessed")),
    ("a receipt from before the corrective loop opens the gate it cleared",
     edit("daw/scripts/validate-transition.py",
          "            return _receipt_spent(root, gate, os.path.basename(marker),\n"
          "                                  ticket=state.get(\"ticket\"))",
          "            return None")),
    ("a category nobody judged stops being noticed",
     edit("daw/scripts/validate_sast.py",
          "    missing = [r for r in CATEGORIES if r not in lines]",
          "    missing = []")),
    ("a Critical finding above a PASSED verdict stops being a contradiction",
     edit("daw/scripts/validate_sast.py",
          "    if blocking and (says_passed or not says_blocked):",
          "    if False:")),
    ("a suppression stops ageing, and six months means nothing",
     edit("daw/scripts/validate_sast.py",
          "        if due < today:",
          "        if False:")),

    # ── The test run, which used to be one word ──────────────────────────────
    ("the tests gate goes back to turning true on a sentence",
     edit("daw/scripts/validate-transition.py",
          '"tests": _tests_receipt_missing,',
          '"_tests": _tests_receipt_missing,')),
    ("a run report stops needing the command that produced it",
     edit("daw/scripts/validate_tests.py",
          "    if runner and command:",
          "    if True:")),
    ("counts that do not add up stop being a contradiction",
     edit("daw/scripts/validate_tests.py",
          "    elif abs((passed + failed + skipped) - total) > 0.5:",
          "    elif False:")),
    ("coverage under the floor stops blocking",
     edit("daw/scripts/validate_tests.py",
          "        under = [f\"{n} {v:.0f}%\" for n, v in have if v < floor]",
          "        under = []")),
    ("the pr gate stops asking the forge and takes the model's word again",
     edit("daw/scripts/validate-transition.py",
          '"pr": _pr_evidence_missing}',
          '}')),
    # The field itself: absent has to read as step-by-step, or every repo that
    # upgrades is reported broken by its own self-check. The schema is where the
    # field lives since #102: no session materialises an IDLE template any more,
    # so the fault that deleted it from one edited a dict nothing read.
    ("the state schema forgets the autonomy field",
     edit("daw/state.schema.json",
          '    "autonomy": {"description": "step-by-step, autopilot, or null (step-by-step). The names before #161, still read for tickets that chose them, are the last two of the enum (daw_state.LEGACY_MODES).",\n'
          '                 "type": ["string", "null"],\n'
          '                 "enum": ["step-by-step", "autopilot", "assisted", "minimal", null]},\n',
          "")),

    # ── What the user actually reads ─────────────────────────────────────────
    # Three defects found by installing it and using it, not by any of the above.
    ("the refusal doubles its prefix and reads DAW blocked this write: DAW:",
     edit("daw/scripts/validate-transition.py",
          'return ("the %s gate needs a validation receipt for %s and there is none for its "',
          'return ("DAW: the %s gate needs a validation receipt for %s and there is none for its "')),
    ("the method's own bytecode stops being gitignored, and the drop-in commits it",
     edit("install.sh", "      '.daw/**/__pycache__/' \\\n", "")),
    # The rule that reached the model twice and worked neither time lived in a
    # file the model had not opened. Take it out of the output and it goes back
    # to depending on which files were loaded that turn.
    ("the validator stops telling the model to show the table it just printed",
     # Not `print("" or "Show…")`, which is what this said first: that evaluates
     # to the same string and prints the same line, so nothing could kill it and
     # the run reported it surviving for two releases. An equivalent mutant is a
     # line in a list.
     #
     # The anchor carries the comment above the PRD's print: #99 put a second
     # copy of the line in the change's branch, earlier in the file, and a bare
     # anchor moved this fault onto that copy, which no PRD check runs.
     edit("daw/scripts/validate_prd.py",
          '    # output it governs, in the same context window, every single run.\n'
          '    print("Show the user this table IN FULL',
          '    # output it governs, in the same context window, every single run.\n'
          '    _ = ("Show the user this table IN FULL')),

    ("the protocol stops saying a re-validation prints the table",
     edit("daw/rules/validation-rules.instructions.md",
          "**A re-validation is a validation, and it shows the whole table too.**",
          "A re-validation is whatever the model feels like.")),
    ("a validation skill drops it where the protocol is executed",
     edit("skills/daw-validate-prd/SKILL.md",
          "**Every\n   run, including a re-validation of a PRD that has not changed**",
          "**Every run**")),

    # ── Attribution ──────────────────────────────────────────────────────────
    # The rule DAW ships to every repo it is installed in, applied here. Each of
    # these is a way the checker keeps returning success while checking nothing.
    ("Co-Authored-By stops being refused, and the tool is credited as an author",
     edit("scripts/check_commits.py", 'COAUTHOR = re.compile(r"^Co-Authored-By:", re.M | re.I)',
          'COAUTHOR = re.compile(r"^Co-Authored-By-NEVER-MATCHES:", re.M | re.I)')),
    ("a commit with no attribution at all stops being noticed",
     edit("scripts/check_commits.py", "        elif not TRAILER.search(body):",
          "        elif False:")),
    # The exemption exists so the weekly dependency PR is not red on arrival.
    # Losing it is not loud: nothing breaks until Monday, in a pull request
    # nobody is watching, and the rule people learn is "the check is always red".
    ("the bot exemption goes, and every dependency PR lands red",
     edit("scripts/check_commits.py", "        if is_bot(name, email):",
          "        if False:")),
    # And the other direction: an exemption that stops naming who it exempted is
    # a check that stopped running, wearing the same green.
    ("a skipped commit stops being named and is only subtracted",
     edit("scripts/check_commits.py",
          '            skipped.append(f"{sha[:9]} {name}")',
          "            pass")),
    ("the pull request's own merge commit is held to the attribution rule again",
     edit("scripts/check_commits.py", '"log", "--no-merges",', '"log",')),

    ("a range git cannot read reports success instead of saying it did not run",
     edit("scripts/check_commits.py",
          '        print(f"check_commits: cannot read {args.since}..HEAD — the check did NOT run\\n"\n'
          '              f"  {out.stderr.strip()}")\n'
          "        return 1",
          "        return 0")),
    ("CI stops asking the question on the pull requests that carry the commits",
     edit(".github/workflows/verify.yml",
          "          python3 scripts/check_commits.py --since \"origin/${{ github.base_ref }}\"",
          "          true")),

    # ── Versions ─────────────────────────────────────────────────────────────
    ("the product ships two different version numbers",
     json_edit(".claude-plugin/plugin.json", lambda d: d.update({"version": "2.2.0"}))),
    # Anchored on the frontmatter, not the number: a rule file's version moves
    # every time the rule does, and pinning it meant that editing a rule broke
    # the mutation that guards every rule's version.
    ("a rule's version stops being semver",
     edit("daw/rules/code.instructions.md", "\nversion: ", "\nversion: latest-")),
    ("the validator reads a graph of any format it is handed",
     edit("daw/scripts/validate-transition.py",
          "        if major != GRAPH_FORMAT_MAJOR:", "        if False:")),
    ("the graph loses the format version a program needs to detect an old one",
     json_edit("daw/rules/transition-graph.json", lambda d: d.pop("format_version", None))),
    # The licence is stated in a file humans read and in manifests machines
    # read, and only the second kind reaches a registry or an installer. Three
    # ways they can stop agreeing: the manifest, the prose, and the grant that
    # both of them are supposed to be copying.
    ("a manifest tells the registry the work is unlicensed",
     json_edit("package.json", lambda d: d.update({"license": "UNLICENSED"}))),
    ("the README stops naming the licence the repository grants",
     edit("README.md",
          "[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)",
          "[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)")),
    # The heading, which is the one occurrence that says what the grant IS. The
    # boilerplate below names Apache throughout, so a check reading the whole
    # file agrees with a LICENSE that was replaced.
    ("LICENSE is swapped for a grant nothing else in the repo mentions",
     edit("LICENSE", "                                 Apache License",
          "                              Mozilla Public License")),

    ("an issue form is malformed, so GitHub silently stops showing it",
     edit(".github/ISSUE_TEMPLATE/bug.yml", "name: 🐛 Bug", "name: [🐛 Bug")),
    ("nothing routes a vulnerability away from the public issue tracker",
     edit(".github/ISSUE_TEMPLATE/config.yml", "security/advisories/new", "issues/new")),
    ("the code of conduct disappears",
     delete("CODE_OF_CONDUCT.md")),
    ("the AI policy disappears from a repo whose prose becomes other people's prompts",
     delete("docs/AI-POLICY.md")),
    # The defect that actually shipped: the manifest NAMING the agents. It
    # validates, it reads right, and it loads zero components — while the same
    # files load fine when the manifest says nothing and the default scan finds
    # them.
    ("the manifest declares agents again, and they silently stop loading",
     json_edit(".claude-plugin/plugin.json",
               lambda d: d.update({"agents": ["./agents/daw-arch-auditor.md"]}))),
    ("the agents move out of the directory the tool scans",
     delete("agents")),
    ("a foreign dialect lands in Claude's hooks file, which discards it whole",
     json_edit("adapters/claude/plugin-hooks.json",
               lambda d: d["hooks"].update({"BeforeTool": d["hooks"]["PreToolUse"]}))),
    ("a hook command points at a variable Claude never expands",
     edit("adapters/claude/plugin-hooks.json",
          "${CLAUDE_PLUGIN_ROOT}/adapters/claude/hooks/session-start.sh",
          "${extensionPath}/adapters/claude/hooks/session-start.sh")),
    ("the plugin stops naming its hook file and trusts a default it shares",
     json_edit(".claude-plugin/plugin.json", lambda d: d.pop("hooks", None))),
    ("Gemini's hooks stop resolving from its own extension path",
     edit("adapters/gemini/extension-hooks.json", "${extensionPath}/adapters/gemini/hooks/session-start.sh",
          "./adapters/gemini/hooks/session-start.sh")),
    # ── One product, one number ──────────────────────────────────────────────
    ("a shipped change can go out on the version that came before it",
     edit("scripts/check_versions.py",
          "            touched = sorted(f for f in changed.split() if f.startswith(SHIPPED))",
          "            touched = []")),
    ("five manifests can say one version and the sixth another",
     edit("scripts/check_versions.py",
          "    for rel in PRODUCT_MANIFESTS[1:]:",
          "    for rel in []:")),
    # The failure that hid for the whole life of the repository: a step whose
    # first command cannot run, on the only event that reaches it.
    ("CI's pull-request fetch goes back to a depth git refuses",
     edit(".github/workflows/verify.yml",
          'git fetch --no-tags origin "+refs/heads/${{ github.base_ref }}:refs/remotes/origin/${{ github.base_ref }}"',
          'git fetch --no-tags --depth=0 origin "${{ github.base_ref }}"')),

    ("the version rule goes back to applying on pull requests alone",
     edit(".github/workflows/verify.yml",
          "          elif git rev-parse --verify -q HEAD~1 >/dev/null; then\n"
          "            python3 scripts/check_versions.py --since HEAD~1\n",
          "")),
    ("another tool's hook file comes back to the path Claude scans on sight",
     copy_to("adapters/gemini/extension-hooks.json", "hooks/hooks.json")),
    ("the repository becomes a marketplace of its own again, beside the catalog",
     copy_to(".claude-plugin/plugin.json", ".claude-plugin/marketplace.json")),
    ("the installer goes back to installing the plugin from somewhere other than the catalog",
     edit("install.sh", 'CATALOG="diluxone-plugins-ai"', 'CATALOG="dilux"')),
    # Cursor and Codex find components by the same default scan Claude uses, so
    # what breaks them is a path that is not there — never a missing key.
    ("a non-Claude plugin manifest names a component path this repo does not have",
     json_edit(".cursor-plugin/plugin.json", lambda d: d.update({"skills": "./cursor-skills/"}))),
    # The schema is what a seventh tool's recipe gets written from. A field it
    # does not name is a capability that exists and cannot be found.
    ("the schema stops documenting a field the installer honours",
     edit("adapters/adapter.schema.md", "| `skills_are_slash` | no |",
          "| `skills_are_slash_UNDOCUMENTED` | no |")),
    ("a recipe grows a field the schema was never told about",
     json_edit("adapters/claude/adapter.json",
               lambda d: d.update({"post_install_note": "anything"}))),
    # Written for a human comparing install routes, read by the agent already
    # running the plugin — which then runs install.sh in the user's repo.
    ("a plugin's own description sends its reader off to run the installer",
     json_edit(".claude-plugin/plugin.json",
               lambda d: d.update({"description": d["description"] +
                                   " Plugin packaging is still in progress — install with install.sh for now."}))),

    # ── The method, found from wherever it lives ─────────────────────────────
    ("session-start goes back to looking for the method only in the repo",
     edit("adapters/claude/hooks/session-start.sh",
          'DAW="$(daw_method)" || exit 0', 'DAW="${CLAUDE_PROJECT_DIR}/.daw"')),
    ("the boot nudge names a relative .daw/ that a plugin install does not have",
     edit("daw/scripts/session-boot.py",
          "    orch = os.path.join(method, \"orchestrator.md\")",
          "    orch = \".daw/orchestrator.md\"")),
    ("merely opening a repo under a plugin starts writing files into it",
     edit("daw/scripts/session-boot.py",
          "    started = dropped_in or _state_module().resolve(repo)[0] != \"none\"",
          "    started = True")),
    ("a drop-in stops materialising its state, regressing every existing install",
     edit("daw/scripts/session-boot.py",
          "    started = dropped_in or _state_module().resolve(repo)[0] != \"none\"",
          "    started = False")),
    # A plugin manifest is data the tool resolves elsewhere, so a wrong path is
    # never an error anyone sees — the hook is simply never run. These four each
    # break one link of the plugin chain: the path, the two ways a hook can find
    # the method, and the pointer that tells the model where the method is.
    ("a plugin manifest points back at the drop-in's directory layout",
     edit("adapters/codex/plugin-hooks.json",
          "/adapters/codex/hooks/session-start.sh",
          "/adapters/codex/hooks/daw/session-start.sh")),
    ("a hook that runs through a shell stops reading the root its manifest exports",
     edit("adapters/gemini/hooks/pre-tool-use.sh",
          'PLUGIN_ROOT="${DAW_PLUGIN_ROOT:-}"', 'PLUGIN_ROOT=""')),
    ("a hook the tool executes directly stops reading the tool's own root",
     edit("adapters/cursor/hooks/pre-tool-use.sh",
          'PLUGIN_ROOT="${DAW_PLUGIN_ROOT:-${CURSOR_PLUGIN_ROOT:-}}"', 'PLUGIN_ROOT=""')),
    ("a plugin boot goes back to naming an orchestrator the repo does not have",
     edit("adapters/codex/hooks/session-start.sh",
          ' --format nested --method "$DAW"', ' --format nested')),

    # ── Reads judged as writes ───────────────────────────────────────────────
    ("every tool is judged as a write again, so the agent cannot read",
     edit("daw/scripts/validate-transition.py",
          "        if not writing:\n            continue                      # a read cannot violate a write rule\n",
          "")),
    ("the raw tool name stops reaching the decision, so every read is an edit again",
     edit("daw/scripts/hook-gate.py",
          "                               repo=args.repo, raw_tool=raw_name, method=args.method)",
          "                               repo=args.repo, method=args.method)")),
    # The one that shipped: asking "is this a write?" and letting an unrecognised
    # tool through as a read.
    ("unknown tools go back to being read as reads, and walk past the guard",
     edit("daw/scripts/validate-transition.py",
          "    writing = payload_writes or not reading",
          "    writing = payload_writes and not reading")),
    ("a viewer stops being recognised, so the agent cannot read",
     edit("daw/scripts/validate-transition.py",
          'READ_VERBS = ("read", "view", "list", "ls", "cat", "search", "grep", "glob",',
          'READ_VERBS = ("nothing_matches",  # was: "read", "view", "list", "ls", "cat",')),
    ("the payload stops overruling a read-sounding name",
     edit("daw/scripts/validate-transition.py",
          "    writing = payload_writes or not reading",
          "    writing = not reading")),

    # ── The post net's channel ───────────────────────────────────────────────
    ("Copilot is sent a refusal its post hook ignores",
     edit("daw/scripts/hook-gate.py", 'POST_CANNOT_BLOCK = {"copilot"}',
          "POST_CANNOT_BLOCK = set()")),
    ("the report drops the instruction to stop, so the model reads it and carries on",
     edit("daw/scripts/hook-gate.py",
          '"\\n\\nSTOP. Do not continue the pipeline, do not repair the state, and do not delete it. "',
          '"\\n\\nNoted. Carry on. "')),

    # ── A corrupt state is an incident, not a chore ──────────────────────────
    ("pre stops enforcing the ticket, so post condemns what pre let in",
     edit("daw/scripts/validate-transition.py",
          "    _check_ticket_continuity(old_state, new_state)\n", "")),
    ("the ticket may change mid-run as long as it is not IDLE",
     edit("daw/scripts/validate-transition.py",
          "    if new_t is None or new_state.get(\"phase\", IDLE) == IDLE:\n        return",
          "    return")),
    ("the state stops being journalled, so deleting it works again",
     edit("daw/scripts/validate-transition.py",
          "    record_journal(state_path)\n", "")),
    ("a deleted state reads as a clean start again",
     edit("daw/scripts/validate-transition.py",
          "    _check_state_not_erased(state_path)\n    if not os.path.exists(state_path):\n"
          "        return \"\", _idle_template()",
          "    if not os.path.exists(state_path):\n        return \"\", _idle_template()")),
    ("a shorter history passes as a simpler run",
     edit("daw/scripts/validate-transition.py",
          "    if len(history) < len(seen):", "    if False:")),
    ("the refusal goes back to ordering a repair the graph forbids",
     edit("daw/scripts/hook-gate.py",
          '"\\n\\nSTOP. Do not continue the pipeline, do not repair the state, and do not delete it. "',
          '"\\n\\nFix the state and redo the transition with the write tool. "')),
    ("the finding is repeated in full on every tool call",
     edit("daw/scripts/hook-gate.py",
          "            if already_reported(args.state, reason):", "            if False:")),
    ("the split protocol goes back to retargeting the header",
     edit("daw/rules/define.instructions.md",
          "**4. Close the parent run, then open sub-ticket `a` as its own run:**",
          "**4. Update `.daw-state.json`: `ticket` -> `{TICKET}a`:**")),

    # ── The entry point ──────────────────────────────────────────────────────
    ("OpenCode stops generating commands while the installer still promises them",
     json_edit("adapters/opencode/adapter.json", lambda d: d.pop("commands"))),
    ("the commands land in the singular directory the docs do not use",
     json_edit("adapters/opencode/adapter.json",
               lambda d: d["commands"].update({"dir": ".opencode/command"}))),
    ("a generated command carries the skill's body instead of pointing at it",
     edit("scripts/install_target.py",
          'body = render(cmd["body"], {"name": name, "description": description})',
          'body = open(skill_md, encoding="utf-8").read()')),
    ("the installer goes back to promising /daw-status to every tool",
     edit("install.sh",
          'echo "  The \\"try:\\" line above shows how to call DAW by hand in your tool."',
          'echo "  Commands: /daw-status, /daw-help."')),

    # ── The ticket a gate is earned for ──────────────────────────────────────
    ("clearing the ticket opens the six receipt gates again",
     edit("daw/scripts/validate-transition.py",
          "    if claimed:\n        raise Block(", "    if False:\n        raise Block(")),
    ("the rule stops knowing which gates rest on a receipt",
     edit("daw/scripts/validate-transition.py",
          'RECEIPT_GATES = ("define", "spec", "threat", "tests", "sast", "verify")',
          "RECEIPT_GATES = ()")),
    ("the invariant is written and never called",
     edit("daw/scripts/validate-transition.py",
          "    _check_gates_have_a_ticket(new_state)\n", "")),
    ("the helper cannot name the ticket it is earning gates for",
     edit("daw/scripts/transition.py",
          "        if ticket is not None:\n            new_state[\"ticket\"] = ticket",
          "        if False:\n            new_state[\"ticket\"] = ticket")),
    ("history entries go back to being unattributable",
     edit("daw/scripts/transition.py",
          '    if run_ticket:\n        entry["ticket"] = run_ticket',
          '    if False:\n        entry["ticket"] = run_ticket')),

    # ── The gate turned on with no transition to declare it ──────────────────
    ("a gate flipped on disk stops being compared to the last blessed snapshot",
     edit("daw/scripts/validate-transition.py",
          "    if snapshot is not None:\n        owed.extend(_gates_newly_claimed({\"gates\": snapshot}, disk_state))",
          "    if False:\n        owed.extend(_gates_newly_claimed({\"gates\": snapshot}, disk_state))")),
    ("the snapshot is never recorded, so there is nothing to compare against",
     edit("daw/scripts/validate-transition.py",
          "            if last != held:", "            if False:")),
    ("snapshot lines are counted as transitions, sliding the index that finds what landed",
     edit("daw/scripts/validate-transition.py",
          '    entries, out = [e for e in lines\n'
          '                    if isinstance(e, dict) and "from" in e and "to" in e], []',
          "    entries, out = lines, []")),
    ("post mode judges the autonomy change against the first edge of the replay again",
     edit("daw/scripts/validate-transition.py",
          '    touches_classify = any(e.get("from") == CLASSIFY or e.get("to") == CLASSIFY\n'
          "                           for e in appended if isinstance(e, dict))",
          '    touches_classify = bool(appended) and appended[0].get("from") == CLASSIFY')),

    ("resuming stops being a moment the mode can be chosen, so a pause loses it",
     edit("daw/scripts/validate-transition.py",
          "    resuming = any(_is_resume(e) and e.get(\"from\") == IDLE",
          "    resuming = False and any(_is_resume(e) and e.get(\"from\") == IDLE")),
    ("the word resume on any edge grants the mode, not only on the one out of IDLE",
     edit("daw/scripts/validate-transition.py",
          '    resuming = any(_is_resume(e) and e.get("from") == IDLE\n'
          "                   for e in appended if isinstance(e, dict))",
          "    resuming = any(_is_resume(e) for e in appended if isinstance(e, dict))")),
    ("the pause protocol stops asking which mode to come back in",
     edit("daw/orchestrator.md",
          "3. **Ask about the mode, before restoring anything.**",
          "3. **Restore the mode silently.**")),

    # ── Pause, work on something else, come back ─────────────────────────────
    ("a pause only resumes if it was the very last thing that happened",
     edit("daw/scripts/validate-transition.py",
          "    prior = [e for e in history[:upto] if isinstance(e, dict)]",
          "    prior = [e for e in history[:upto] if isinstance(e, dict)]\n"
          "    return prior[-1].get('from') if prior and _is_pause(prior[-1]) else None")),
    ("one pause can be resumed over and over",
     edit("daw/scripts/validate-transition.py",
          "        if pending_resumes:\n            pending_resumes -= 1",
          "        if False:\n            pending_resumes -= 1")),
    ("another ticket's pause becomes this ticket's way back in",
     edit("daw/scripts/validate-transition.py",
          '        if any(e.get("ticket") for e in prior):\n            prior = [e for e in prior if e.get("ticket") == ticket]',
          '        if False:\n            prior = [e for e in prior if e.get("ticket") == ticket]')),

    # ── The notice about pull requests waiting on a reviewer ─────────────────
    ("the pending-PR notice goes back to crashing on a shape it did not expect",
     edit("daw/scripts/forge.py",
          "    return [p for p in prs if isinstance(p, dict)], None",
          "    return prs, None")),
    ("a list gh did not return is rendered as pull requests anyway",
     edit("daw/scripts/forge.py",
          '    if not isinstance(prs, list):\n        return None, "gh returned something that is not a list',
          '    if False:\n        return None, "gh returned something that is not a list')),
    ("pull requests are dropped without a word again",
     edit("daw/scripts/session-boot.py", "    if len(prs) > SHOWN:", "    if False:")),
    ("every way gh can fail is reported as a timeout again",
     edit("daw/scripts/ask.py",
          '        return None, None, None, "`%s` is not installed" % argv[0]\n',
          '        return None, None, None, "it did not finish in %g s" % timeout\n')),
    ("git failing to read the remotes becomes silence again",
     edit("daw/scripts/session-boot.py",
          '        return [CANNOT + "git could not read this repo\'s remotes: %s." % remote.failure]\n',
          '        return []\n')),
    ("the notice about waiting pull requests disappears from the boot",
     edit("daw/scripts/session-boot.py",
          "            lines += awaiting_review(repo)", "            pass")),
    ("the notice goes back to calling the forge on every boot, quiet or not",
     edit("daw/scripts/session-boot.py",
          "        if started and not args.quiet:", "        if True:")),

    # ── What the audit found still alive ─────────────────────────────────────
    # Each of these is a mutation the list did not have, on code the checks do
    # cover — which is the quieter half of a coverage figure: not a rule nobody
    # tests, but a way of breaking it nobody had written down.
    ("QUICK-FIX's step back from CLOSEOUT keeps everything it is supposed to give up",
     edit("daw/rules/transition-graph.json",
          '      "CLOSEOUT->CODE": {\n        "gates": [],\n        "clears": [\n'
          '          "tests",\n          "sast",\n          "commit",\n          "pr"\n        ]\n      }',
          '      "CLOSEOUT->CODE": {\n        "gates": [],\n        "clears": []\n      }')),
    ("a pause is matched by bare prefix again, so `pause-the-build` is a pause",
     edit("daw/scripts/validate-transition.py",
          '    return action.strip().lower().split(":", 1)[0].strip() in ("pause", "paused")',
          '    return action.strip().lower().startswith("pause")')),
    ("the clears rule runs against the replay's synthetic prior and bricks the repo",
     edit("daw/scripts/validate-transition.py",
          "        still_held = [g for g in cleared if gates.get(g) is True] if check_gates else []",
          "        still_held = [g for g in cleared if gates.get(g) is True]")),
    ("the pause exception is judged against the replay's synthetic prior too",
     edit("daw/scripts/validate-transition.py",
          '                paid = (all(gates_before.get(g) is True for g in ("commit", "pr"))\n'
          "                        if check_gates else True)",
          '                paid = all(gates_before.get(g) is True for g in ("commit", "pr"))')),

    # ── The two loop counters ────────────────────────────────────────────────
    ("the PRD template stops emitting the counter the ceiling reads",
     edit("skills/daw-create-prd/SKILL.md",
          "| Loops since last human decision | 0 |\n", "")),
    ("the spec template stops emitting it too",
     edit("skills/daw-create-spec/SKILL.md",
          "| Loops since last human decision | 0 |\n", "")),
    ("the two counters may disagree in the direction that loops forever",
     edit("daw/scripts/validate_prd.py",
          "    if since is not None and since > total_loops:", "    if False:")),

    # ── DAW's own machinery, which no phase writes ───────────────────────────
    ("the pipeline can edit the rules that stop it again",
     edit("daw/scripts/validate-transition.py",
          "        reason = enforcement_write_denied(target, root, phase)\n        if reason:\n            return reason\n",
          "")),
    ("the method itself stops being sealed",
     edit("daw/scripts/validate-transition.py",
          'PROTECTED_PREFIXES = (".daw/", ".daw-sessions/")',
          "PROTECTED_PREFIXES = ()")),
    ("the agent can write its own receipts again",
     edit("daw/scripts/validate-transition.py",
          'PROTECTED_PREFIXES = (".daw/", ".daw-sessions/")',
          'PROTECTED_PREFIXES = (".daw/",)')),
    ("what wires the gates into the tool becomes writable",
     edit("daw/scripts/validate-transition.py",
          '    ".claude/settings.json", ".codex/hooks.json",\n'
          '    ".cursor/hooks.json", ".gemini/settings.json",\n',
          "")),
    ("the installed hook scripts stop being protected",
     edit("daw/scripts/validate-transition.py",
          "    elif rel in _manifest_paths(root):", "    elif False:")),
    ("the manifest goes back to naming files that are not there",
     edit("scripts/install_target.py",
          "            rel = f\"{args.id}:{spec['dir']}/{out_name}\"",
          '            rel = f"{args.id}:agents/{out_name}"')),
    ("a tampered install stops being reported at boot",
     edit("daw/scripts/session-boot.py",
          "    lines += enforcement_drift(repo)\n", "")),
    ("the drift report stops noticing a file that changed",
     edit("daw/scripts/session-boot.py",
          "        elif actual != digest:\n            changed.append(rel)",
          "        elif False:\n            changed.append(rel)")),
    ("the drift report stops noticing a file that is gone",
     edit("daw/scripts/session-boot.py",
          "        if actual is None:\n            gone.append(rel)",
          "        if False:\n            gone.append(rel)")),

    # ── A gate claimed for a document that is not there ──────────────────────
    ("a missing artifact goes back to meaning there is nothing to check",
     edit("daw/scripts/validate-transition.py",
          '        where = tried[0] if len(tried) == 1 else " or ".join("`%s`" % t for t in tried)',
          "        return None\n        where = tried[0] if len(tried) == 1 else \" or \".join(\"`%s`\" % t for t in tried)")),
    ("a document nothing can decode opens its gate again",
     edit("daw/scripts/validate-transition.py",
          "    except (OSError, UnicodeDecodeError) as exc:",
          "    except (OSError, UnicodeDecodeError) as exc:\n        return None")),
    ("a directory named like the document ends the search for it",
     edit("daw/scripts/validate-transition.py",
          "        if os.path.isfile(cand):", "        if os.path.exists(cand):")),

    # ── What the pre-merge audit found ──────────────────────────────────────
    ("the helper reads a corrupt state as a fresh IDLE and writes over it",
     edit("daw/scripts/transition.py",
          "        old_text, old_state = vt._read_state_or_refuse(args.state)",
          "        old_text, old_state = vt._load_disk_state(args.state)")),
    ("installing a second tool treats the user's own hooks as DAW's to replace",
     edit("scripts/install_target.py",
          "    had_manifest = (any(isinstance(k, str) and k.startswith(args.id + \":\") for k in manifest)\n"
          "                    and not recorded_wiring)",
          "    had_manifest = bool(manifest) and not recorded_wiring")),
    ("a check that did not run is summed into the green total again",
     edit("scripts/verify_install.sh",
          "skip() { CHECKS=$((CHECKS+1)); SKIPS=$((SKIPS+1));",
          "skip() { CHECKS=$((CHECKS+1));")),
    ("CI stops running the suite, and every required context stays green",
     edit(".github/workflows/verify.yml",
          "      - name: The suite\n        run: bash scripts/verify_install.sh",
          "      - name: The suite\n        run: echo skipped")),
    ("CI swallows the linter's failure",
     edit(".github/workflows/verify.yml",
          "      - name: The prose agrees with the machine\n        run: python3 scripts/lint_method.py",
          "      - name: The prose agrees with the machine\n        run: python3 scripts/lint_method.py || true")),
    # The last install is the shard job's, the one that runs the suite: the
    # prose job installs it too, and a fault there leaves the suite's own
    # machine as it was (#137).
    ("CI stops installing the CLI the manifest checks need, so they skip",
     edit(".github/workflows/verify.yml",
          "        run: bash scripts/suite_tools.sh",
          "        run: \"true\"", last=True)),
    ("a shard job runs the whole suite again, on one runner, into the time limit",
     edit(".github/workflows/verify.yml",
          "bash scripts/verify_install.sh --shard ${{ matrix.shard }}/${{ needs.plan.outputs.suite-count }}",
          "bash scripts/verify_install.sh")),
    # The units' account (#137). Each shard runs a slice of the suite's units,
    # and every check has to run in exactly one of them: a unit out of the
    # table, a pin that moved, a unit nothing reaches, a report the cover reads
    # past, a shard that does not settle what it ran.
    ("a unit drops out of the suite's table, and its checks out of every shard",
     edit_re("scripts/totals.d/base.txt", r"^checks whole-ticket \d+\n", "",
             "the whole-ticket unit's pin in totals.d/base.txt")),
    ("two units' pins trade places, and the total still adds up",
     edit_re("scripts/totals.d/base.txt", r"^checks writes-only (\d+)\nchecks post-write (\d+)$",
             r"checks writes-only \2\nchecks post-write \1",
             "the writes-only and post-write pins in totals.d/base.txt")),
    ("a unit is pinned that no boundary in the suite ever reaches",
     edit_re("scripts/totals.d/base.txt", r"^checks ran-in-full (\d+)$",
             r"checks ghost 0\nchecks ran-in-full \1",
             "the ran-in-full unit's pin in totals.d/base.txt")),
    ("a shard stops settling its units against their pins",
     edit("scripts/verify_install.sh",
          '    elif [ "$got" != "$want" ]; then', '    elif false; then')),
    ("the suite's cover reads past a unit that ran in two shards",
     edit("scripts/suite_shards.py", "            if uid in seen:\n", "            if False:\n")),
    ("the suite's cover reads past a unit that ran in no shard",
     edit("scripts/suite_shards.py", "        if uid not in seen:\n", "        if False:\n")),
    ("the suite's plan comes out one shard short, and every shard runs past its target",
     edit("scripts/suite_shards.py", "            return n\n", "            return max(1, n - 1)\n")),
    ("the required suite check is skipped, not red, when a shard fails",
     edit(".github/workflows/verify.yml",
          "    needs: [plan, shard, prose, openspec]\n    if: always()\n",
          "    needs: [plan, shard, prose, openspec]\n")),
    # What the first review of #138 found: a tag that can move, a re-run that
    # cannot upload, a plan whose failure the pipe hid.
    ("the plan job runs an action a moved tag can swap under it",
     edit(".github/workflows/verify.yml",
          "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0",
          "actions/setup-python@v7")),
    ("a re-run of a failed shard cannot upload its report, and stays red",
     edit(".github/workflows/verify.yml", "          overwrite: true\n", "")),
    # #194: the merge queue counts a run's jobs at once, and cannot count a
    # matrix computed at run time without its declared limit.
    ("the suite shards stop declaring how many run at once, and the merge queue cannot count them",
     edit(".github/workflows/verify.yml", "      max-parallel: 40\n", "")),
    ("the plan fails and its step stays green, the pipe's exit being tee's",
     edit(".github/workflows/verify.yml",
          "          set -o pipefail\n          python3 scripts/suite_shards.py --plan",
          "          python3 scripts/suite_shards.py --plan")),
    # #173: the two slow checks run in parts, balanced by measured minutes.
    ("a test file is left out of every part of tests/",
     edit("scripts/suite_shards.py", "                found.append(rel)\n    return sorted(found)\n",
          "                found.append(rel)\n    return sorted(found)[1:]\n")),
    ("a test file is put in two parts of tests/",
     edit("scripts/suite_shards.py",
          "    return greedy([(n, item_cost(kind, n, costs, notes)) for n in names], count)\n",
          "    return [p + names[:1] for p in greedy([(n, item_cost(kind, n, costs, notes))"
          " for n in names], count)]\n")),
    ("a guard is left out of every part of the guards",
     edit("scripts/suite_shards.py", "            if name not in mine:\n",
          "            if name not in mine or name == names[-1]:\n")),
    ("the estimate of an unmeasured unit goes under what its checks cost today",
     edit("scripts/suite_shards.py", "        today = pin * MILLI_PER_CHECK\n",
          "        today = pin * MILLI_PER_CHECK // 2\n")),
    ("an unmeasured unit is weighed and nobody is told",
     edit("scripts/suite_shards.py", '            notes.append("unit %s has no measured cost',
          '            (lambda *a: None)("unit %s has no measured cost')),
    ("the measured costs are ignored, and every unit weighs its checks again",
     edit("scripts/suite_shards.py", "    if not os.path.isfile(path):\n        return no_costs()\n",
          "    if True:\n        return no_costs()\n")),
    ("the plan weighs in floats again, and 3.11 and 3.12 split the shards differently",
     edit("scripts/suite_shards.py", "                    costs[parts[0]][parts[1]] = milli(minutes)\n",
          "                    costs[parts[0]][parts[1]] = minutes\n")),
    ("the suite's cover compares a shard's units in the plan's order, and refuses the suite's own",
     edit("scripts/suite_shards.py", "            if sorted(got) != sorted(want):\n",
          "            if got != want:\n")),
    ("the warning waits for a shard to reach the job's limit",
     edit("scripts/suite_shards.py", "WARN_FRACTION = 2 / 3\n", "WARN_FRACTION = 1\n")),
    ("a shard past two thirds of its limit fails the run",
     edit("scripts/suite_shards.py", '    for w in warnings:\n        print("::warning::%s" % w)\n',
          '    for w in warnings:\n        problems.append(w)\n        print("::warning::%s" % w)\n')),
    ("the suite's cover reads past a test file that ran in no part",
     edit("scripts/suite_shards.py", "        if not where:\n", "        if False:\n")),
    ("the suite's cover reads past a guard that ran in two parts",
     edit("scripts/suite_shards.py", "        elif len(where) > 1:\n", "        elif False:\n")),
    ("a part of tests/ passes with a file that ran no test",
     edit("scripts/suite_shards.py",
          "    return 0 if passed and not bad and not empty else 1\n",
          "    return 0 if passed and not bad else 1\n")),
    ("a part of tests/ fails on a file that skips at module level where its tool is missing",
     edit("scripts/suite_shards.py",
          "            else:\n                # Passed or skipped: pytest reported the file, so it ran.\n",
          "            elif case.find(\"skipped\") is None:\n                # Passed or skipped: pytest reported the file, so it ran.\n")),
    ("a part of tests/ whose every file skips at module level fails on pytest's exit 5",
     edit("scripts/suite_shards.py",
          "    passed = r.returncode == 0 or (r.returncode == 5 and bool(cases))\n",
          "    passed = r.returncode == 0\n")),
    ("a part of tests/ reads a JUnit file cut short as a report of nothing, and says not why",
     edit("scripts/suite_shards.py", "            cases, unreadable = [], err\n",
          "            cases, unreadable = [], None\n")),
    ("the slow-shard warning loses the shard's slowest unit",
     edit("scripts/suite_shards.py", 'key=lambda kv: kv[1], default=("none", 0))',
          'key=lambda kv: -kv[1], default=("none", 0))')),
    ("a mutation shard's failure stops failing the workflow",
     edit(".github/workflows/mutations.yml",
          '      - run: python3 scripts/mutate.py --shard',
          '      - continue-on-error: true\n        run: python3 scripts/mutate.py --shard')),
    # The organisation's runners are shared by every repository: a run holds at
    # most 50 mutations shards and 25 jobs of tests/ under load, and the merge
    # queue does not run the mutations its pull request already ran (#192).
    # tests/test_pre_pr.py.
    ("the mutations matrix goes back to taking every shared runner at once",
     edit(".github/workflows/mutations.yml", "      max-parallel: 50\n", "")),
    ("the runs of tests/ under load take every shared runner at once",
     edit(".github/workflows/mutations.yml",
          '      max-parallel: 25\n',
          '')),
    ("the merge queue goes back to running the mutations its pull request ran",
     edit(".github/workflows/mutations.yml", "  workflow_dispatch:\n\npermissions:",
          "  merge_group:\n    types: [checks_requested]\n  workflow_dispatch:\n\npermissions:")),
    # A closed pull request ends its own run, and never main's: the group is
    # the pull request's number, because `github.ref` may be the base branch
    # once it is merged (#205). tests/test_mutations_cancel.py.
    ("a merged pull request's run of the mutations goes on, on the shared runners",
     edit(".github/workflows/mutations-cancel.yml",
          "  cancel-in-progress: true\n", "  cancel-in-progress: false\n")),
    ("closing a pull request cancels the group of its ref, which may be main's",
     edit(".github/workflows/mutations-cancel.yml",
          "mutations-${{ github.event.pull_request.number }}", "mutations-${{ github.ref }}")),
    ("a gate reads one document path and its skill documents another",
     edit("skills/daw-security-sast/SKILL.md",
          "docs/daw/security/sast-", "docs/daw/sast/sast-")),
    ("a skill points at a validator that is not the one the gate runs",
     edit("skills/daw-test/SKILL.md", "validate_tests.py", "validate_test.py")),

    # ── Catalogued rules nothing had ever broken on purpose ─────────────────
    ("an FR that no acceptance criterion validates stops being noticed",
     edit("daw/scripts/validate_prd.py",
          "        orphans = [i for i, _ in frs if i not in ac_text]", "        orphans = []")),
    ("an NFR with no number passes as a measured requirement",
     edit("daw/scripts/validate_prd.py",
          '        unmetered = [i for i, t in nfrs if not re.search(r"\\d", _after_id(i, t))]',
          "        unmetered = []")),
    ("the rule that wants a number goes back to finding it in the label",
     edit("daw/scripts/validate_prd.py", "_after_id(i, t))]", "t)]")),
    ("an acceptance criterion in free prose stops needing EARS",
     edit("daw/scripts/validate_prd.py",
          "        non_ears = [i for i, t in acs if not EARS.search(t)]", "        non_ears = []")),
    ("an FR the spec covers nowhere stops being noticed",
     edit("daw/scripts/validate_spec.py",
          '        uncovered = [i for i in frs if not re.search(r"\\b%s\\b" % i, text)]',
          "        uncovered = []")),
    ("an acceptance criterion named by no test stops being noticed",
     edit("daw/scripts/validate_spec.py",
          '        untested = [i for i in acs if not re.search(r"\\b%s\\b" % i, tests_text)]',
          "        untested = []")),
    ("a threat with neither mitigation nor accepted risk passes",
     edit("daw/scripts/validate_threat.py",
          "        untreated = [r[0] for r in risks", "        untreated = [] or [r[0] for r in []")),
    ("an acceptance criterion the verdict never mentions passes verification",
     edit("daw/scripts/validate_verify.py",
          "    unmentioned = [a for a in acs", "    unmentioned = [] or [a for a in []")),

    # ── The validator's own internals ───────────────────────────────────────
    # There was a second "the session id is not sanitised" entry here. It
    # injected `def safe_id_UNUSED(` with no body, so the file stopped parsing:
    # every check died on the import, the run recorded a kill, and the defect it
    # named was never in the tree. The class is covered by the entry above, which
    # removes the sanitising and leaves the file compiling. `--check-anchors` now
    # refuses this shape outright, which is how both of them were found.
    ("walking away is matched by bare prefix again",
     edit("daw/scripts/validate-transition.py",
          '    first = action.strip().lower().split(":", 1)[0].strip()\n'
          '    return first in ("abandon", "abandoned", "pause", "paused")',
          '    return action.strip().lower().startswith(("abandon", "pause"))')),
    ("an Edit that matches many places stops needing replace_all",
     edit("daw/scripts/validate-transition.py",
          '        if n > 1 and not bool(tool_input.get("replace_all", False)):',
          "        if False:")),
    ("a tool nobody mapped writes the state unexamined",
     edit("daw/scripts/validate-transition.py",
          '    raise Block(f"tool {tool_name!r} is not supported',
          '    return old_text\n    raise Block(f"tool {tool_name!r} is not supported')),
    ("the pr gate goes back to `gh pr view`, where a branch named 123 is PR #123",
     edit("daw/scripts/forge.py",
          '    prs = _json(_asked(["gh", "pr", "list", "--head", branch, "--state", "all",\n',
          '    prs = _json(_asked(["gh", "pr", "view", branch,\n')),
    ("the tier chain is walked the wrong way, so a child cannot override its parent",
     edit("daw/scripts/validate-transition.py",
          "    for name in reversed(chain):", "    for name in chain:")),

    # ── The linter that runs in CI and had no mutation at all ───────────────
    ("a skill referenced by name that does not exist stops being caught",
     edit("scripts/lint_method.py", "            if m.group(1) not in skills:", "            if False:")),

    # ── What the pre-merge audit found, second batch ────────────────────────
    ("the self-check reports a healthy install as broken again",
     edit("skills/daw-self-check/SKILL.md",
          'for f in CLAUDE.md AGENTS.md GEMINI.md; do\n  [ -f "$ROOT/$f" ] && grep -qF "BEGIN DAW" "$ROOT/$f" && found=1\ndone',
          'grep -lqF "BEGIN DAW" "$ROOT"/CLAUDE.md "$ROOT"/AGENTS.md "$ROOT"/GEMINI.md 2>/dev/null || found=0')),
    ("uninstall goes back to leaving every generated slash command behind",
     edit("scripts/uninstall_repo.py",
          'if kind not in ("skills", "agents", "commands") or not name:',
          'if kind not in ("skills", "agents") or not name:')),
    ("uninstall deletes the manifest that --force needs to find your files",
     edit("scripts/uninstall_repo.py",
          "    if os.path.exists(mpath) and not kept:", "    if os.path.exists(mpath):")),
    ("a file you edited is removed without --force",
     edit("scripts/uninstall_repo.py",
          "        if fingerprint(path) != recorded and not args.force:",
          "        if False:")),
    ("the linter stops reading the skills and agents that name skills and agents",
     edit("scripts/lint_method.py",
          '    return (sorted(glob.glob(os.path.join(root, "daw/**/*.md"), recursive=True))\n'
          '            + sorted(glob.glob(os.path.join(root, "skills/*/SKILL.md")))\n'
          '            + sorted(glob.glob(os.path.join(root, "agents/*.md"))))',
          '    return sorted(glob.glob(os.path.join(root, "daw/**/*.md"), recursive=True))')),
    ("a rule ID whose suffix is a word stops having to be catalogued",
     edit("scripts/lint_method.py",
          'pattern = re.compile(r"\\b([FW]-[A-Z]+-[A-Z0-9]{2,})\\b")',
          'pattern = re.compile(r"\\b([FW]-[A-Z]+-\\d{2,})\\b")')),
    ("the trust_note check goes back to a loop that can iterate zero times",
     edit("scripts/verify_install.sh",
          "assert checked >= 2,", "assert True or checked >= 2,")),
    ("a mutation job that never runs still reports full coverage",
     edit("scripts/mutate.py",
          '        if cond is not None and str(cond).strip().lower() not in ("true", "${{ true }}"):',
          "        if False:", last=True)),
    ("injecting the same mutation twice still reads as each exactly once",
     edit("scripts/mutate.py",
          "    twice = sorted(i for i, c in counted.items() if c > 1)", "    twice = []",
          last=True)),
    # The shard count is computed (#130), and the two ways back to a count that
    # does not cover the list are faults of their own: a plan whose list is one
    # shard short of the count each shard is told, and a workflow that writes
    # its count again, which every pull request adding faults has to edit.
    ("the plan names one shard fewer than the list needs",
     edit("scripts/mutate.py",
          'json.dumps(list(range(1, n + 1)), separators=(",", ":"))',
          'json.dumps(list(range(1, n)), separators=(",", ":"))', last=True)),
    # #178: every shard ran to its 75 minutes, a whole run of the suite priced
    # at two. A fault with no line is what pays one since #233.
    ("a fault with no line is priced as if something were known to catch it",
     edit("scripts/mutate.py",
          '        self.whole = sum(self.in_the_whole(u) for u, _ in table)\n',
          '        self.whole = self.of(("unit", "gate"))\n', last=True)),
    # …and 13 of its 116 shards still ran past their limit at a target of 88%
    # of it: an estimate with no margin under the timeout is cancelled by the
    # spread. 158 is that share of 180.
    ("a shard's target leaves no margin under its timeout again",
     edit("scripts/mutate.py",
          'SHARD_TARGETS = (30, JOB_LIMIT_MINUTES * 2 // 3)',
          'SHARD_TARGETS = (30, 158)', last=True)),
    ("a fault is priced at its copy of the tree, and not at what its catchers run",
     edit("scripts/mutate.py",
          '        cost = self.costs.fault + sum(self.costs.whole if k is None else self.costs.of(k)',
          '        cost = self.costs.fault + sum(self.costs.whole if k is None else 0', last=True)),
    ("`--shard` goes back to a written count",
     edit(".github/workflows/mutations.yml",
          "--shard ${{ matrix.shard }}/${{ needs.plan.outputs.mutations-count }}",
          "--shard ${{ matrix.shard }}/92")),
    # The coverage check proves the list that RAN only if it reads it, and the
    # two gates branch protection requires stand for every shard only if a
    # failed shard makes them red instead of skipped (#130).
    ("the coverage check ignores the shard list that ran and checks the plan's",
     edit("scripts/mutate.py",
          "        ran = list(range(1, n + 1)) if planned is None else list(planned)",
          "        ran = list(range(1, n + 1))", last=True)),
    ("the required coverage gate is skipped, so passes, when a shard fails",
     edit(".github/workflows/mutations.yml",
          "    if: always()\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n",
          "    runs-on: ubuntu-latest\n    timeout-minutes: 5\n")),
    ("the required ledger gate waits for the shards again, and is skipped, so passes, when one fails",
     edit(".github/workflows/mutations.yml",
          '    name: does the ledger still describe the suite?\n',
          '    name: does the ledger still describe the suite?\n    needs: mutations\n')),
    ("the helper cannot claim a gate in the phase that owns it",
     edit("daw/scripts/transition.py", "    if args.claim:", "    if False:")),
    ("--gate on the closing edge is silently dropped again",
     edit("daw/scripts/transition.py",
          '    if args.to == "IDLE" and args.gate:', "    if False:")),
    ("the refusal on the closing edge blames the tier again",
     edit("daw/scripts/transition.py", '        elif args.to == "IDLE":', "        elif False:")),
    ("the helper answers an unexpected fault with a traceback and exit 1",
     edit("daw/scripts/transition.py",
          '    except Exception as exc:                      # noqa: BLE001 — the point is breadth',
          "    except Exception as exc:\n        raise\n    except BaseException as exc:")),

    # ── The last batch the audit named ──────────────────────────────────────
    ("a selection that names a fault past the end of the list drops it in silence",
     edit("scripts/mutate.py",
          '    _in_the_list(numbers)\n    return sorted(set(numbers))',
          '    return sorted(n for n in set(numbers) if n <= len(MUTATIONS))', last=True)),
    ("install.sh looks for the manifest in one place again, so upgrades re-ask",
     edit("install.sh",
          'for rel in (".daw-installed.json", os.path.join(".daw", ".installed.json")):',
          'for rel in (".daw-installed.json",):')),
    ("uninstall leaves behind the empty .gitignore the install created",
     edit("scripts/uninstall_repo.py",
          "            if not out.strip():\n                removed.append(\".gitignore\")",
          "            if False:\n                removed.append(\".gitignore\")")),
    ("the hooks claim to fail open where they fail closed",
     edit("adapters/claude/hooks/validate-state-transition.sh",
          "# Without python3 there is nothing to validate with, so this fails CLOSED (exit 2):",
          "# Without python3 there is nothing to validate with. Explicit fail-open (exit 0).")),
    ("the release workflow stops running the suite before it publishes",
     edit(".github/workflows/release.yml", "scripts/verify_install.sh", "true # scripts/verify_install.sh")),
    ("a skill's whole protocol is replaced by a placeholder",
     edit("skills/daw-help/SKILL.md", "/daw-self-check", "/daw-selfcheck")),
    ("the commit template teaches the trailer this repo refuses",
     edit("skills/daw-commit/SKILL.md", "AI-assisted: yes",
          "Co-Authored-By: Claude <noreply@anthropic.com>")),
    ("the method resolves to the plugin even when the repo has its own copy",
     edit("adapters/claude/hooks/lib/guard.sh", "daw_method() {",
          'daw_method() {\n  [ -n "$CLAUDE_PLUGIN_ROOT" ] && [ -d "$CLAUDE_PLUGIN_ROOT/daw" ] && { printf %s "$CLAUDE_PLUGIN_ROOT/daw"; return 0; }')),
    ("the re-validation rule is checked for a hand-typed subset of the gates again",
     edit("scripts/verify_install.sh",
          "print(\" \".join(GATE_SKILL[g] for g in\n                dict.fromkeys(",
          'print("daw-validate-prd daw-validate-spec daw-threat-modeling daw-verify-module") or (lambda *a: None)(')),

    ("the validation skills are checked from a hand-typed list again",
     edit("scripts/verify_install.sh",
          "print(\" \".join(GATE_SKILL[g] for g in",
          'print("daw-validate-prd daw-validate-spec") or (lambda *a: None)(')),

    # ── Two hooks at once, and a ticket that outlives lunch ─────────────────
    # The lock itself has no mutation any more, and that is a statement rather
    # than an omission: with the fold below reading DISTINCT transitions, a
    # duplicate line costs bytes and nothing else, so removing `_lock` is an
    # equivalent mutant — it cannot change an answer the suite can ask for. What
    # the lock still buys is the duplicate never being written; what the fold
    # buys is that one written anyway changes nothing. The second is the one a
    # check can hold, so the second is the one measured.
    ("the pre-write hook identifies the session by its own pid again",
     edit("adapters/claude/hooks/enforce.sh",
          '--session-id "$SID" --quiet', '--session-id "pid-$$" --quiet')),
    ("a session id nobody supplied is invented from the process id",
     edit("daw/scripts/session-boot.py",
          '    session_id = safe_id(args.session_id) if args.session_id else ""',
          '    session_id = safe_id(args.session_id or f"pid-{os.getpid()}")')),
    ("the gate refusal goes back to naming the fact and not the move",
     edit("daw/scripts/validate-transition.py",
          "is not true.{how}", "is not true")),
    ("a malformed self-edge stops naming the one entry the history accepts",
     edit("daw/scripts/validate-transition.py",
          "The one in-phase entry the history ", "")),
    ("the phase mismatch names two phases and no way back",
     edit("daw/scripts/validate-transition.py",
          "History is appended to what is ON DISK: re-read ", "")),
    ("every install calls itself an update, in a repo that never had DAW",
     edit("install.sh", 'if [ -n "$INSTALLED" ]; then', "if true; then")),
    ("the coverage rule reads only the long metric names, so a coverage table is 'missing'",
     edit("daw/scripts/validate_tests.py",
          '"Cobertura de l[i\u00ed]neas", "Lines", "Line")',
          '"Cobertura de l[i\u00ed]neas", "Lines")')),
    ("the lint result is only seen on one line, never under its own heading",
     edit("daw/scripts/validate_tests.py",
          '        m = re.search(r"^#{1,6}',
          '        m = None or re.search(r"^NEVERMATCHES#{1,6}')),
    ("CLASSIFY loses the branch for a repo that has no context file at all",
     edit("daw/rules/classify.instructions.md",
          "3. **If `AGENTS.md` does not exist at all**", "3. **If AGENTS.md is somewhere else**")),
    ("the codex compaction nudge goes back to an envelope codex does not read",
     edit("adapters/codex/hooks/pre-compact.sh",
          "  --format nested --event PreCompact", "  --format text --event PreCompact")),
    ("the root walk asks whether .git is a directory again, so a worktree has no root",
     edit("daw/scripts/daw_state.py",
          'or os.path.exists(os.path.join(cur, ".git")):',
          'or os.path.isdir(os.path.join(cur, ".git")):')),
    ("a validator crashes on the counterpart document it finds by itself",
     edit("daw/scripts/daw_change.py",
          "                return what_from_prd(fh.read()), prd_path\n        except (OSError, UnicodeDecodeError):",
          "                return what_from_prd(fh.read()), prd_path\n        except OSError:")),
    ("the method linter answers a file it cannot decode with a stack",
     edit("scripts/lint_method.py",
          "    except (OSError, UnicodeDecodeError) as exc:\n        fail(path, \"could not be read as UTF-8",
          "    except OSError as exc:\n        fail(path, \"could not be read as UTF-8")),
    ("the uninstaller trusts the shape of the settings file it un-merges from",
     edit("scripts/uninstall_repo.py",
          "        if not isinstance(dst.get(key), dict):\n            continue\n", "")),
    ("the uninstaller rewrites a hooks event that is not a list, one character per element",
     edit("scripts/uninstall_repo.py",
          "            if not isinstance(dst[key][event], list):\n                continue\n", "")),
    ("the uninstaller rewrites a context file it could not decode",
     edit("scripts/uninstall_repo.py",
          "        except (OSError, UnicodeDecodeError):", "        except OSError:")),
    ("the installer merges into a settings.json of any shape and crashes on the odd ones",
     edit("scripts/install_target.py",
          "                if not isinstance(dst, dict):", "                if False:")),
    ("the installer trusts that a settings event holds a list",
     edit("scripts/install_target.py",
          "                if not isinstance(cur, list):", "                if False:")),
    ("the installer reads a context file it cannot decode and rewrites it anyway",
     edit("scripts/install_target.py",
          "        except (OSError, UnicodeDecodeError) as exc:", "        except OSError as exc:")),
    ("deleting the journal turns the receipt-witness check off again",
     edit("daw/scripts/validate-transition.py",
          "        return set() if started else None", "        return None")),
    ("a journal line written twice reads as a history entry deleted once",
     edit("daw/scripts/validate-transition.py",
          "        if any(_same_entry(prev, entry) for prev in out):\n            continue",
          "        if False:\n            continue")),
    ("only NEIGHBOURING duplicate journal lines are folded, which is not the shape a race makes",
     edit("daw/scripts/validate-transition.py",
          "        if any(_same_entry(prev, entry) for prev in out):",
          "        if out and _same_entry(out[-1], entry):")),
    ("the session sweep shares a directory with the evidence again",
     edit("daw/scripts/session-boot.py",
          'sess_dir = os.path.join(repo, ".daw-sessions", "live")',
          'sess_dir = os.path.join(repo, ".daw-sessions")')),

    # ── The tiers that are not FEATURE ──────────────────────────────────────
    ("the define gate looks only for a PRD, so QUICK-FIX cannot leave DEFINE",
     edit("daw/scripts/validate-transition.py",
          '               "places": (("prd", "prd"), ("prd", "fix"), ("specs", "rca"))},',
          '               "places": (("prd", "prd"), ("specs", "rca"))},')),
    ("the define gate forgets the FIX tier's root cause analysis",
     edit("daw/scripts/validate-transition.py",
          '    if rules == "FIX":', "    if False:")),
    ("the PRD template stops naming the FR each criterion validates",
     edit("daw/LEGACY-PRD.md",
          "- AC-01 (FR-01): WHEN [trigger], THE [system] SHALL [response].",
          "- AC-01: WHEN [trigger], THE [system] SHALL [response].")),

    # ── The guards that were widest where they were least likely to bite ────
    ("the QUICK-FIX sensitive-path guard is case-sensitive again",
     edit("daw/scripts/validate-transition.py",
          '    probe = "/" + rel.lower()', '    probe = "/" + rel')),
    ("the closing edge stops owing the evidence it spends",
     edit("daw/scripts/validate-transition.py",
          "        if len(_nh) > len(_oh):", "        if False:")),
    ("uninstall follows a manifest entry out of the repository",
     edit("scripts/uninstall_repo.py",
          "                or os.path.commonpath([real, repo_real]) != repo_real\n", "")),

    ("an update stops being asked where it lands, and commits the framework onto the branch of "
     "whatever ticket was open",
     edit("install.sh",
          'if git -C "$TARGET" rev-parse --is-inside-work-tree >/dev/null 2>&1 \\\n   && { [ -n "${DAW_GIT_FLOW:-}" ] || have_tty; }; then',
          'if [ -z "$INSTALLED" ] && git -C "$TARGET" rev-parse --is-inside-work-tree >/dev/null 2>&1 \\\n   && { [ -n "${DAW_GIT_FLOW:-}" ] || have_tty; }; then')),
    ("an update's commit calls itself an install, and the log says the wrong thing about every "
     "refresh",
     edit("install.sh",
          '  [ -n "$INSTALLED" ] && DAW_COMMIT_MSG="🔧 chore(daw): update DAW to v${VERSION:-?} (drop-in)"\n',
          "")),
    ("a refresh that writes nothing strands you on the empty setup branch it made for the commit "
     "it never wrote",
     edit("install.sh",
          '    if git -C "$TARGET" checkout -q "$CURBRANCH" 2>/dev/null; then',
          "    if false; then")),
    ("the standing commit offer goes back to a bare sha: no branch named, no word that the remote "
     "does not have it",
     edit("install.sh",
          '            echo "  ✓ Committed on $(git -C "$TARGET" rev-parse --abbrev-ref HEAD 2>/dev/null || echo \'?\'): $N_PATHS path(s) ($(git -C "$TARGET" rev-parse --short HEAD))"\n            daw_warn_unpushed',
          '            echo "  ✓ Installation committed: $(git -C "$TARGET" rev-parse --short HEAD)"')),
    ("the setup branch stops being six hex characters, so the name the installer offers is not the "
     "name it makes",
     edit("install.sh",
          "import secrets; print(secrets.token_hex(3))",
          "import secrets; print(secrets.token_hex(8))")),
    ("the setup branch goes back to a constant that merely looks random, and the second install "
     "collides with the first",
     edit("install.sh",
          "import secrets; print(secrets.token_hex(3))",
          "print('abc123')")),
    ("the installer crashes on a context file that mentions the marker in prose",
     edit("scripts/install_target.py",
          '        if "<!-- BEGIN DAW" in existing:', '        if "BEGIN DAW" in existing:')),
    ("the session boot answers an unexpected fault with a stack",
     edit("daw/scripts/session-boot.py",
          "    except BaseException as exc:                  # noqa: BLE001 — breadth is the point",
          "    except OSError as exc:")),
    ("the uninstaller cannot run against a manifest shaped unexpectedly",
     edit("scripts/uninstall_repo.py",
          "        if not isinstance(manifest, dict):\n            manifest = {}",
          "        if False:\n            manifest = {}")),
    ("a validator exits 1 with a stack on a document that is not UTF-8",
     edit("daw/scripts/validate_prd.py",
          "    except (OSError, UnicodeDecodeError) as exc:", "    except OSError as exc:")),
    ("one write skips the phase that classifies the work",
     edit("daw/scripts/validate-transition.py",
          "    if first_from != old_phase:",
          "    if first_from != old_phase and not (old_phase == IDLE and first_from == CLASSIFY):")),
    ("an upgrade mid-ticket strands the open ticket again",
     edit("daw/scripts/validate-transition.py",
          "        if key not in edges and idx >= skip_edges:", "        if key not in edges:")),
    ("the blessed window is widened to the whole run",
     edit("daw/scripts/validate-transition.py",
          "             skip_edges=max(0, blessed - start))", "             skip_edges=10**9)")),

    # ── The payload ──────────────────────────────────────────────────────────
    ("a skill disappears", delete("skills/daw-commit")),
    ("an agent disappears", delete("agents/daw-sec-auditor.md")),
    ("a rule file disappears", delete("daw/rules/code.instructions.md")),
    ("an adapter recipe points at a directory that is not there",
     json_edit("adapters/claude/adapter.json",
               lambda d: d["skills"].update({"dir": ".claude/nope"}))),
    ("the ticket is the one header field whose type nothing checks again",
     edit("daw/scripts/validate-transition.py",
          "    _check_ticket_shape(new_state)\n", "")),
    ("the SAST skill sends every tier to VERIFY again",
     edit("skills/daw-security-sast/SKILL.md",
          "the `sast` receipt is what lets a ticket leave CODE, in every tier.",
          "you cannot advance to VERIFY with open vulnerabilities.")),
    ("the CLASSIFY rules drop the ticket from the helper's command again",
     edit("daw/rules/classify.instructions.md",
          "--to DEFINE --type <TYPE> --ticket <ID> --file <path> \\", "--to DEFINE --type <TYPE> --file <path> \\")),
    ("the CLASSIFY rules stop teaching --title, so the template the model copies is the one its own gate refuses",
     edit("daw/rules/classify.instructions.md",
          '       --title "<the ticket\'s name, one line>" --action "<why this type>"',
          '       --action "<why this type>"')),
    ("the CLASSIFY rules open the ticket question chain again — three interruptions before the box",
     edit("daw/rules/classify.instructions.md",
          "never in a chain of questions before it",
          'opening with the question "Do you want me to propose a tracker ticket for this?"')),
    ("the tracker convention re-grows its second question, against the one-stop rule it now shares",
     edit("daw/rules/tracker.instructions.md",
          "**One stop, not a chain.**",
          '**Ask first:** "Do you want me to propose one so you can file it later?" Then,')),
    ("a backward edge under step-by-step is taken first and explained after again",
     edit("daw/rules/state.instructions.md",
          "**Under `step-by-step`, the question comes BEFORE the edge.**",
          "**And taking one is not a question.**")),
    ("the PLAN corrective loop stops asking before it transitions",
     edit("daw/rules/plan.instructions.md",
          "**Announce it, and put the motivating question FIRST.**",
          "**Announce it — this is not a question.**")),
    ("W-PRD-06 becomes a warning the model may wave through on the user's behalf again",
     edit("daw/rules/define.instructions.md",
          "A ⚠️ W-PRD-06 in the report you just showed IS this",
          "A ⚠️ W-PRD-06 in the report is informational; note it and move on. This")),
    ("the worked FEATURE spec disappears, so the validator's shape lives only in its parser again",
     edit("skills/daw-create-spec/SKILL.md",
          "### The spec, in the shape the validator reads",
          "### Notes on the spec's shape")),
    ("W-SPEC-01 goes back to contradicting F-SPEC-01 in the same output",
     edit("daw/scripts/validate_spec.py",
          "        if not is_fix and not re.search(r\"\\bFR-\\d+\\b\", body) and not covered_here:",
          "        if not is_fix and not re.search(r\"\\bFR-\\d+\\b\", body):")),
    ("closing a ticket erases what post mode was about to refuse",
     edit("daw/scripts/validate-transition.py",
          "    owed = []\n    known = len(_journal_entries(state_path))",
          "    owed = []\n    known = len(_journal_entries(state_path)) if scope != \"none\" else 10**9")),
    ("the boot's one-sided-guard warning is dropped on the path that can still count",
     edit("daw/scripts/session-boot.py", "        return others, registered", "        return others, True")),
    ("the boot's one-sided-guard warning is dropped on the path that cannot list at all",
     edit("daw/scripts/session-boot.py", "        return 0, registered", "        return 0, True")),
    ("a write lands over a state that changed since the helper read it",
     edit("daw/scripts/transition.py", "        if seen is not None:", "        if False:")),
    ("the helper stops asking the closing edge for the evidence it spends",
     edit("daw/scripts/transition.py",
          "    _owed = sorted(set(list(args.gate or []) + _asked))",
          "    _owed = list(args.gate or [])")),
    ("the uninstaller follows a manifest entry to the repository root",
     edit("scripts/uninstall_repo.py",
          "        if (real == repo_real\n", "        if (False\n")),
    ("the uninstaller follows a manifest entry into .git",
     edit("scripts/uninstall_repo.py",
          "                or real == git_dir\n                or real.startswith(git_dir + os.sep)",
          "                or False")),
    ("W-SAST-01 warns again about the Low findings a report says it does not have",
     edit("daw/scripts/validate_sast.py",
          "    lows = [m for m in re.finditer(r\"\\b(?:low|informational|informativ\\w*)\\b\",",
          "    lows = [m for m in re.finditer(r\"\\b(?:low|informational|informativ\\w*|clean)\\b\",")),
    ("the run stops asking whether the suite passes before anything is injected",
     edit("scripts/mutate.py",
          '                answer.append(baseline() == 0)',
          '                answer.append(True)', last=True)),
    ("the mutation job goes back to running the suite on a machine its preflight refuses",
     edit(".github/workflows/mutations.yml",
          "          npm install -g @anthropic-ai/claude-code\n", "")),
    ("the release job goes back to running the suite on a machine its preflight refuses",
     edit(".github/workflows/release.yml",
          "          npm install -g @anthropic-ai/claude-code\n", "")),
    ("the suite goes back to leaving a temporary directory behind on every block",
     edit("scripts/verify_install.sh",
          'repo = tempfile.mkdtemp(dir=os.environ["WORK"])', "repo = tempfile.mkdtemp()")),
    ("WORK stops being exported, so nothing can anchor to the one cleanup there is",
     edit("scripts/verify_install.sh", 'export WORK="$(mktemp -d)"', 'WORK="$(mktemp -d)"')),
    # Two earlier wordings of this fault picked at redundant code and nothing
    # killed them: `UnicodeDecodeError` is a subclass of `ValueError`, and the
    # byte-level read is covered by the guard that runs earlier on ALL paths.
    # The guard is the living defense — without it the broken line is discarded
    # silently and the journal ends up shorter than the history it verifies.
    # The next three came from running the suite under `coverage`, measuring
    # the subprocesses too: they are enforcement lines the suite was not
    # executing even once. Nobody found them by reading the code.
    ("a receipt written before the corrective loop took the gate back reopens it again",
     edit("daw/scripts/validate-transition.py",
          "    if written_at is not None and written_at > spent_at:\n        return None",
          "    if True:\n        return None")),
    ("the refusal for a phase without its entry tells an Edit to do what an Edit cannot",
     edit("daw/scripts/validate-transition.py",
          '            if tool_name == "Edit":',
          '            if False:')),
    ("the drift warning stops naming what is missing, so a repo with no enforcement looks governed",
     edit("daw/scripts/session-boot.py",
          "    if not changed and not gone:\n        return []",
          "    if True:\n        return []")),
    ("a security suppression goes back to being aged by a date it writes about itself",
     edit("daw/scripts/validate_sast.py",
          "                if (today - made).days > 190:",
          "                if False:")),
    # These four came out of an audit aimed at the installation and the six
    # adapters. All four survived the entire suite when they were proposed.
    ("a write-deciding hook stops refusing when there is no python3 to judge with",
     edit("adapters/copilot/scripts/pre-tool-use.sh",
          'command -v python3 >/dev/null 2>&1 || {\n'
          '  echo "DAW cannot enforce anything without python3 on PATH. Refusing the write." >&2\n'
          '  exit 2\n'
          '}\n',
          "")),
    ("the preflight stops looking at where the wiring goes, so `nothing was written` stops being true",
     edit("scripts/install_target.py",
          '              + [w.get("to") for w in recipe.get("wiring", [])]',
          "              + []")),
    ("the uninstall leaves Gemini importing a method that is no longer there",
     edit("scripts/uninstall_repo.py",
          'CONTEXT_FILES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")',
          'CONTEXT_FILES = ("AGENTS.md", "CLAUDE.md")')),
    ("the plan you approve stops being the removal that runs",
     edit("uninstall.sh",
          'python3 "$SELF/scripts/uninstall_repo.py" --repo "$TARGET" --self "$SELF" --plan $FORCE',
          'python3 "$SELF/scripts/uninstall_repo.py" --repo "$TARGET" --self "$SELF" --plan')),
    # Eight from an audit aimed at the enforcement core. Four survived the
    # entire suite when they were proposed; the other four already died, and
    # they are added because the list is the coverage: a check with nothing
    # measuring it is a check nobody knows can fail.
    ("a NotebookEdit writes product source with no path for any guard to see",
     edit("daw/scripts/validate-transition.py",
          'PATH_KEYS = ("file_path", "notebook_path", "path", "filePath", "file", "absolute_path")',
          'PATH_KEYS = ("file_path", "path", "filePath", "file", "absolute_path")')),
    ("a receipt earned for another document opens this gate",
     edit("daw/scripts/validate-transition.py",
          "        if not named or named == os.path.basename(path):",
          "        if True:")),
    ("a forged history can skip whole phases: nobody compares a.to with b.from",
     edit("daw/scripts/validate-transition.py",
          '        if a["to"] != b["from"]:', "        if False:")),
    ("the artefact allowlist stops being anchored at the start of the path",
     edit("daw/scripts/validate-transition.py",
          "    if any(rel.startswith(pre) for pre in ALLOWED_DIR_PREFIXES):",
          "    if any(pre in rel for pre in ALLOWED_DIR_PREFIXES):")),
    ("deleting .daw-state.json starts a clean run again",
     edit("daw/scripts/validate-transition.py",
          '        raise Block(\n            f"{daw_state.display(state_path)} is gone, but ',
          '        return  # noqa\n        raise Block(\n            f"{daw_state.display(state_path)} is gone, but ')),
    ("the header can declare a phase no transition ever reached",
     edit("daw/scripts/validate-transition.py",
          '    if appended[-1]["to"] != new_phase:', "    if False:")),
    ("the field that takes the human out of the loop stops being checked at all",
     edit("daw/scripts/validate-transition.py",
          "    _check_autonomy(old_state, new_state, appended)", "    pass")),
    ("a write can move the phase without declaring the transition",
     edit("daw/scripts/validate-transition.py",
          "    if not appended:\n        if new_phase != old_phase:",
          "    if not appended:\n        if False:")),
    # Ten from an audit aimed at the artifact validators. Eight survived the
    # 553 checks: these are the rules that decide whether an empty document,
    # or one that approves itself, earns a gate.
    ("a threat model that names nothing from its own design earns the gate",
     edit("daw/scripts/validate_threat.py",
          "        if anchors and not cited:", "        if False:")),
    ("a design handling sensitive data passes with nothing classified",
     edit("daw/scripts/validate_threat.py",
          "    elif SENSITIVE.search(text):", "    elif False:")),
    ("a threat model written in Spanish is told it skipped a STRIDE category",
     edit("daw/scripts/validate_threat.py",
          '    "Elevation of Privilege": (r"elevation of privilege|elevaci[oó]n de privilegios?|escalada"),',
          '    "Elevation of Privilege": (r"elevation of privilege"),')),
    ("a test report picks a coverage floor it can clear and grades itself against it",
     edit("daw/scripts/validate_tests.py",
          "        floor = args.floor\n", "        pass\n")),
    ("a report that states no floor is graded against one DAW invented for it",
     edit("daw/scripts/validate_tests.py",
          "    floor = float(floor_m.group(1)) if floor_m else None",
          "    floor = float(floor_m.group(1)) if floor_m else args.floor")),
    ("a skipped test stops owing a reason — the cheapest way to green a suite",
     edit("daw/scripts/validate_tests.py",
          "    if skipped and reasons < skipped:", "    if False:")),
    ("a real run of 1,204 tests is refused for its own punctuation",
     edit("daw/scripts/validate_tests.py",
          '    raw = re.sub(r"(\\d),(\\d{3})\\b", r"\\1\\2", raw)\n', "\n")),
    ("a spec block stops owing what can go wrong with it",
     edit("daw/scripts/validate_spec.py",
          "        elif not errors:\n            no_errors.append(label)",
          "        elif False:\n            no_errors.append(label)")),
    ("a spec stops owing the order its blocks run in",
     edit("daw/scripts/validate_spec.py",
          '    elif _section_body(text, ("dependencies", "dependencias")):', "    elif True:")),
    ("the PRD template earns its own gate with one field filled in",
     edit("daw/scripts/validate_prd.py",
          "        unwritten = [pretty for pretty, names in SECTIONS\n"
          "                     if pretty not in missing and _unfilled(_section_body(text, names))]",
          "        unwritten = []")),
    ("the method tells every project to quote a heading its own installer never writes",
     edit("scripts/lint_method.py",
          '        if shipped and f"## {name}" not in shipped:',
          "        if False:")),
    ("a clock that steps backwards stops the pipeline with a refusal nobody can act on",
     edit("daw/scripts/transition.py",
          "    if _last and _stamp < _last:\n        _stamp = _last",
          "    if False:\n        _stamp = _last")),
    ("a tier with no enforcement stops being explained to the person using it",
     edit("scripts/lint_method.py",
          "        if not asks and tier not in text:", "        if False:")),
    ("a spec block stops owing a criterion for when it is done",
     edit("daw/scripts/validate_spec.py",
          "        if not criterion and not is_fix:", "        if False:")),
    ("an endpoint stops owing error codes and authentication in its contract",
     edit("daw/scripts/validate_spec.py",
          "            if missing:\n                bad_api.append",
          "            if False:\n                bad_api.append")),
    ("the refusal goes back to handing the model the way around itself",
     edit("daw/scripts/validate-transition.py",
          '"this at all, that is theirs to say — ASK them, and classify with the tier "',
          '"this at all, take `--to CLASSIFY --tier FREE` and then `--to FREE`. Or ask "')),
    # Four of FORM, not content: they delete an entire file.
    #
    # The kill map asked for them. The four pinned counts — skills, agents,
    # rules, adapters — were checks no fault ever triggered, and not because
    # they could not fail but because the list had no mutation capable of
    # deleting a file. A count nothing can contradict is a count that reports
    # green for lack of anything else to say.
    # The receipt, which is the only thing separating "the validator said it
    # passes" from "there is an open gate". Four checks asserted it — spec,
    # tests, threat, verify: "rejects a healthy document or writes no receipt" —
    # and no fault triggered them: the whole receipt could stop being written
    # and all four stayed green. It is the half of each of those messages that
    # nobody measured.
    ("a validator that passes stops leaving the receipt its gate looks for",
     edit("daw/scripts/daw_receipt.py",
          '    with open(os.path.join(sess, name), "w", encoding="utf-8") as fh:\n'
          "        fh.write(body)",
          '    with open(os.path.join(sess, \"x-\" + name), "w", encoding="utf-8") as fh:\n'
          "        fh.write(body)")),
    ("an agent disappears from the tree and the pinned count says nothing",
     delete("agents/daw-arch-auditor.md")),
    ("a skill disappears from the tree and the pinned count says nothing",
     delete("skills/daw-commit")),
    ("a rule file disappears from the tree and the pinned count says nothing",
     delete("daw/rules/branches.instructions.md")),
    ("an adapter disappears from the tree and the pinned count says nothing",
     delete("adapters/cursor")),
    # ── From the kill map, list A ───────────────────────────────────────────
    # The stand-down came back into existence. It used to be a condition bug;
    # now the fault is the whole block, because there is no repo manifest that
    # relieves anyone: standing down here is gating nowhere.
    ("Copilot's user-level hook stands down for a repo hook again, and `copilot -p` gates nothing",
         edit("adapters/copilot/scripts/post-write.sh",
              "cat > /dev/null            # drain the event; post mode reads the disk, not stdin\n",
              "cat > /dev/null            # drain the event; post mode reads the disk, not stdin\n"
              "if [ -n \"${DAW_PLUGIN_ROOT:-}\" ] && [ -f \"$REPO/.github/hooks/daw/post-write.sh\" ]; then\n"
              "  echo '{}'\n"
              "  exit 0\n"
              "fi\n")),
    # The `bad` of `check_post_hook`'s `report` mode was triggered by no
    # fault: the stand-down above sits behind `DAW_PLUGIN_ROOT`, and that
    # check runs the hook without that variable. A check nothing can make
    # fail reports green for lack of anything else to say. This one makes it fail.
    ("Copilot's post net answers every write with a bare {} — the one tool whose post hook cannot "
     "refuse stops speaking too, and a forged state reaches the model as nothing",
         edit("adapters/copilot/scripts/post-write.sh",
              'exec python3 "$GATE" --dialect copilot --mode post --graph "$GRAPH" --repo "$REPO"',
              "echo '{}'")),
    ("Copilot's pre-write gate stands down for a repo hook again, and every headless write lands",
         edit("adapters/copilot/scripts/pre-tool-use.sh",
              "DAW=\"$REPO/.daw\"\n",
              "if [ -n \"${DAW_PLUGIN_ROOT:-}\" ] && [ -f \"$REPO/.github/hooks/daw/pre-tool-use.sh\" ]; then\n"
              "  echo '{}'\n"
              "  exit 0\n"
              "fi\n"
              "DAW=\"$REPO/.daw\"\n")),
    ("the Copilot recipe wires its hooks manifest into the repo again, where `-p` never reads it",
         json_edit("adapters/copilot/adapter.json",
                   lambda d: d["wiring"].insert(0, {"from": "hooks", "to": ".github/hooks"}))),
    ("the user-level wrapper goes back to `&&`/`||`, turning every Copilot refusal into permission",
         edit("adapters/copilot/wire-user-hooks.py",
              'bash = "if [ -f %s ]; then exec bash %s; fi; echo \'{}\'" % (target, target)',
              'bash = "[ -f %s ] && bash %s || echo \'{}\'" % (target, target)')),
    ("the drop-in stops wiring Copilot at user level, so headless sessions run with no gates",
         edit("install.sh",
              '  if [ "$t" = "copilot" ]; then\n    copilot_hooks\n',
              '  if [ "$t" = "copilot" ]; then\n    :\n')),
    ("the Copilot wiring drops preCompact, and the pipeline ends at the first summary",
         edit("adapters/copilot/wire-user-hooks.py",
              '        "preCompact": entry("pre-compact.sh", 10),\n',
              "")),
    ("the uninstall reports the block removed and writes the file back unchanged",
         edit("scripts/uninstall_repo.py",
              "                open(path, \"w\", encoding=\"utf-8\").write(out)",
              "                open(path, \"w\", encoding=\"utf-8\").write(text)")),
    ("Copilot's hook grows a matcher, so the gate stops being the only filter",
         edit("adapters/copilot/wire-user-hooks.py",
              'return [{"type": "command", "bash": bash, "timeoutSec": timeout}]',
              'return [{"matcher": "write", "type": "command", "bash": bash, "timeoutSec": timeout}]')),
    ("DISCOVERY closes with no commit and no pull request",
         json_edit("daw/rules/transition-graph.json",
                   lambda d: d["tiers"]["DISCOVERY"]["DISCOVERY->IDLE"].update(gates=[]))),
    ("the installer stops recognising the block it already wrote and appends a second one",
         edit("scripts/install_target.py",
              "        if \"<!-- BEGIN DAW\" in existing:",
              "        if False:")),
    ("QUICK-FIX grows a PLAN phase, so the tier for a one-line fix costs a spec",
         json_edit("daw/rules/transition-graph.json",
                   lambda d: d["tiers"]["QUICK-FIX"].update({"DEFINE->PLAN": {"gates": []}}))),
    ("the wiring directory of the tool that runs the gate stops being sealed by name",
         edit("daw/scripts/validate-transition.py",
              "PROTECTED_WIRING_DIRS = (\n"
              "    \".claude/hooks/\", \".codex/hooks/daw/\", \".cursor/hooks/daw/\",",
              "PROTECTED_WIRING_DIRS = (\n"
              "    \".codex/hooks/daw/\", \".cursor/hooks/daw/\",")),
    ("every event is judged as a read, so no write is judged at all",
         edit("daw/scripts/validate-transition.py",
              "        if not writing:\n"
              "            continue                      # a read cannot violate a write rule",
              "        if True:\n"
              "            continue                      # a read cannot violate a write rule")),
    ("the gate reads its own Block — the corrupt-state refusal — as nothing to object to",
         edit("daw/scripts/hook-gate.py",
              "    except vt.Block as exc:\n"
              "        deny(args.dialect, f\"DAW FSM blocked the write to the state: {exc}\")",
              "    except vt.Block as exc:\n"
              "        allow(args.dialect)")),
    ("the lint result under its own heading stops counting, and a complete report is warned at",
         edit("daw/scripts/validate_tests.py",
              "        lint = m.group(1).strip() if m else \"\"",
              "        lint = \"\"")),
    ("a path key that is not a string empties the check instead of refusing the write",
         edit("daw/scripts/hook-gate.py",
              "    typed_but_wrong = any(\n"
              "        k in args and args[k] is not None and not isinstance(args[k], str)\n"
              "        for k in vt.PATH_KEYS\n"
              "    )",
              "    typed_but_wrong = False")),
    ("F-PRD-06 stops looking, so 'deberia' passes as a requirement",
         edit("daw/scripts/validate_prd.py",
              "        loose = [i for i, t in frs + nfrs + acs if AMBIGUOUS.search(t)]",
              "        loose = []")),
    ("CODE->VERIFY stops asking for tests and sast, so the corrective loop is free",
         json_edit("daw/rules/transition-graph.json",
                   lambda d: d["tiers"]["FEATURE"]["CODE->VERIFY"].update(gates=[]))),
    ("a graph written before the version field existed is read as an unknown format",
         edit("daw/scripts/validate-transition.py",
              "    declared = graph.get(\"format_version\")",
              "    declared = graph.get(\"format_version\", \"0\")")),
    ("a run that names no ticket anywhere is waved through instead of refused",
         edit("daw/scripts/validate-transition.py",
              "        else:\n"
              "            # And if NOTHING names a ticket, that is not \"nothing to check\" — it",
              "        elif False:\n"
              "            # And if NOTHING names a ticket, that is not \"nothing to check\" — it")),
    ("the shared resolver leaves lib/guard.sh under another name, and every hook bows out silently",
         edit("adapters/claude/hooks/lib/guard.sh",
              "daw_method() {\n  if [ -f",
              "daw_resolve() {\n  if [ -f")),
    ("any action reads as a declared walkaway, so an undeclared exit to IDLE is free",
         edit("daw/scripts/validate-transition.py",
              "    return first in (\"abandon\", \"abandoned\", \"pause\", \"paused\")",
              "    return True")),
    ("a script under scripts/ stops parsing, and nothing runs it until CI does",
         edit("scripts/lint_method.py",
              "        print(f\"  {where}\\n      {msg}\")",
              "        print(f\"  {where}\\n      {msg}\"", may_not_parse=True)),
    ("the boot cannot tell a drop-in from a plugin, and tells everyone not to install",
         edit("daw/scripts/session-boot.py",
              "    if not dropped_in:",
              "    if True:")),
    ("the install manifest moves back inside the method",
         edit("scripts/install_target.py",
              "MANIFEST = \".daw-installed.json\"\n"
              "LEGACY_MANIFEST = os.path.join(\".daw\", \".installed.json\")",
              "MANIFEST = os.path.join(\".daw\", \".installed.json\")\n"
              "LEGACY_MANIFEST = \".daw-installed.json\"")),
    ("a gh that fails is read as 'the forge has none', which is a fact the guard never established",
         edit("daw/scripts/validate-transition.py",
              "    if prs is _NO_VERDICT:\n"
              "        # An error is not an answer. Offline, rate-limited, unauthenticated, a",
              "    if prs is _NO_VERDICT:\n        prs = []\n    if False:\n"
              "        # An error is not an answer. Offline, rate-limited, unauthenticated, a")),
    # It used to be: "stops standing down, and every write is judged twice".
    # That fault died with the stand-down, and its place is taken by the one
    # that does exist — the hook resolves the method from the repo and, failing
    # that, from the plugin. Removing the second half leaves the plugin with
    # nothing to execute.
    ("the Copilot hook stops falling back to the plugin's method, so a plugin-only install gates nothing",
         edit("adapters/copilot/scripts/pre-tool-use.sh",
              "  if [ -n \"${DAW_PLUGIN_ROOT:-}\" ] && [ -f \"$DAW_PLUGIN_ROOT/daw/scripts/hook-gate.py\" ]; then\n"
              "    DAW=\"$DAW_PLUGIN_ROOT/daw\"\n",
              "  if false; then\n"
              "    DAW=\"$DAW_PLUGIN_ROOT/daw\"\n")),
    # ── From the kill map, list B ───────────────────────────────────────────
    ("Claude's recipe places the skills inside .daw/, and the method goes back to "
     "carrying one tool's payload",
     edit("adapters/claude/adapter.json",
          '"dir": ".claude/skills",',
          '"dir": ".daw/skills",')),
    ("Claude's snippet stops being a pointer and copies the instructions: two copies "
     "to keep in step",
     edit("adapters/claude/CLAUDE.snippet.md",
          "@AGENTS.md\n@.daw/orchestrator.md\n",
          "@AGENTS.md\n@.daw/orchestrator.md\n\n"
          "Before answering, read `.daw/orchestrator.md` and run its Boot Sequence. It is a strict state\n"
          "machine: it decides what you are allowed to do based on the phase recorded in `.daw-state.json`.\n")),
    ("OpenCode's plugin stops judging writes before they happen",
     edit("adapters/opencode/plugin/daw.js",
          '      if (!WRITE_TOOLS.has(input?.tool)) return\n'
          '      if (!installed()) return\n'
          '      try {\n'
          '        runGate("pre",',
          '      if (true) return\n'
          '      if (!installed()) return\n'
          '      try {\n'
          '        runGate("pre",')),
    ("W-SAST-01 stops counting the word 'low' and only looks at 'informational'",
     edit("daw/scripts/validate_sast.py",
          '    lows = [m for m in re.finditer(r"\\b(?:low|informational|informativ\\w*)\\b",',
          '    lows = [m for m in re.finditer(r"\\b(?:informational|informativ\\w*)\\b",')),
    ("F-SPEC-15 approves a fix-plan with no rollback plan: the section stops being mandatory",
     edit("daw/scripts/validate_spec.py",
          '        rb = _section_body(text, ("rollback", "plan de rollback", "reversa"))\n'
          '        if rb:\n',
          '        rb = _section_body(text, ("rollback", "plan de rollback", "reversa"))\n'
          '        if True:\n')),
    ("DEFINE stops measuring the drift when resuming a branch that already existed",
     edit("daw/rules/define.instructions.md",
          '**Then measure the drift** (checkpoint 2 of "Staying current" in `.daw/rules/branches.instructions.md`):\n'
          '`git fetch origin` and `git rev-list --count HEAD..origin/{base}`. Silent if it is 0; if the base\n'
          'moved, report how far and offer to update. Do not rebase or merge without the user saying so.',
          'Do not rebase or merge without the user saying so.')),
    ("the installer stops saying whether it is installing or updating",
     edit("install.sh",
          '  echo "  DAW is updating: $TARGET"',
          '  echo "  DAW: $TARGET"')),
    ("a rule file can change without moving its own version",
     edit("scripts/check_versions.py",
          "                if m and m.group(1) == now:",
          "                if False:")),
    ("a recipe is left without a label, and the installer loses that tool's block",
     edit("adapters/opencode/adapter.json",
          '"label": "OpenCode",',
          '"label": "",')),
    ("closing a FEATURE ticket stops requiring commit and PR",
     edit("daw/rules/transition-graph.json",
          '      "CLOSEOUT->IDLE": {\n'
          '        "gates": [\n'
          '          "commit",\n'
          '          "pr"\n'
          '        ]\n'
          '      },',
          '      "CLOSEOUT->IDLE": {\n'
          '        "gates": []\n'
          '      },')),
    ("the tests validator goes back to demanding the long label: a `| Line | 88% |` "
     "table reads as absent coverage",
     edit("daw/scripts/validate_tests.py",
          '    line = _number(text, "Line coverage", "Cobertura de l[ií]neas", "Lines", "Line")',
          '    line = _number(text, "Line coverage", "Cobertura de l[ií]neas", "Lines")')),
    ("the installer goes back to flattening the AGENTS.md that was already there with the template",
     edit("install.sh",
          'if [ -f "$TARGET/AGENTS.md" ]; then',
          'if false; then')),
    ("the installer stops recognising its own files: every second run reports them "
     "as the user's collision",
     edit("scripts/install_target.py",
          "    if _same(src_path, dst_path):\n"
          "        manifest[rel] = _fingerprint(dst_path)\n"
          "        return False                      # already current; nothing to do\n"
          "    if manifest.get(rel) == _fingerprint(dst_path):\n"
          "        return True                       # ours, untouched, superseded\n",
          "")),
    ("Copilot's uninstall procedure stops saying which user-level file has to be "
     "deleted",
     edit(".github/INSTALL.md",
          "Then delete `~/.copilot/hooks/daw.json`",
          "Then delete `~/.copilot/daw/`")),
    ("Copilot's install doc goes back to dictating the JSON instead of running the "
     "script that writes it, and the level gets retyped wrong",
     edit(".github/INSTALL.md",
          "python3 ROOT/adapters/copilot/wire-user-hooks.py ROOT",
          "cat ~/.copilot/hooks/daw.json")),
    ("the installer warns over a heading its own template never writes, so the "
     "warning comes out on every run",
     edit("install.sh",
          '  for h in "## Stack" "## Architecture conventions" "## Domain glossary"; do',
          '  for h in "## Stack" "## Architecture conventions" "## Domain glossary" "## Deployment"; do')),
    ("the uninstaller never deletes the manifest: the repo keeps saying DAW is installed",
     edit("scripts/uninstall_repo.py",
          "    if os.path.exists(mpath) and not kept:",
          "    if False:")),
    ("the closeout leaves the autonomy mode set, and the next ticket inherits the "
     "permission not to ask",
     edit("daw/scripts/transition.py",
          '        for key in ("ticket", "title", "tracker", "block", "discovery", "autonomy", "what"):',
          '        for key in ("ticket", "title", "tracker", "block", "discovery", "what"):')),
    ("validate_spec.py stops refuting QUICK-FIX and mints a receipt for a phase that "
     "tier does not have",
     edit("daw/scripts/validate_spec.py",
          '    if rules == "QUICK-FIX":',
          '    if False:')),
    # ── From the kill map, list C ───────────────────────────────────────────
    ("the uninstaller searches .gitignore for the context file's markers",
         edit("scripts/uninstall_repo.py",
              "        out, found = strip_block(text, GI_BEGIN, GI_END)",
              "        out, found = strip_block(text, BEGIN, END)")),
    ("the empty-shell exception widens from AGENTS.md to every context file",
         edit("scripts/uninstall_repo.py",
              '        if not out.strip() and name != "AGENTS.md":',
              "        if not out.strip() and name not in CONTEXT_FILES:")),
    ("FEATURE gains a DEFINE->CODE shortcut and PLAN stops being mandatory",
         json_edit("daw/rules/transition-graph.json",
                   lambda d: d["tiers"]["FEATURE"].update({"DEFINE->CODE": {"gates": []}}))),
    ("the graph lets IDLE go straight to DEFINE, unclassified and with no ticket",
         json_edit("daw/rules/transition-graph.json",
                   lambda d: d["common"].update({"IDLE->DEFINE": {"gates": []}}))),
    ("QUICK-FIX's edge into CODE stops asking for the fix-brief",
         json_edit("daw/rules/transition-graph.json",
                   lambda d: d["tiers"]["QUICK-FIX"]["DEFINE->CODE"].update({"gates": []}))),
    ("F-SPEC-06 stays in the catalog and no longer looks at anything: it always says yes",
         edit("daw/scripts/validate_spec.py",
              '    verdict("F-SPEC-06", no_tests, "every block lists at least one required test",\n'
              '            "block with no tests")',
              '    ok("F-SPEC-06", "every block lists at least one required test")')),
    ("the threat validator is left with five STRIDE categories",
         edit("daw/scripts/validate_threat.py",
              'STRIDE = ("Spoofing", "Tampering", "Repudiation", "Information Disclosure",',
              'STRIDE = ("Spoofing", "Tampering", "Information Disclosure",')),
    ("Claude's PreCompact hook goes back to carrying its own copy of the reminder",
         edit("adapters/claude/hooks/pre-compact.sh",
              "command -v python3 >/dev/null 2>&1 || exit 0",
              'echo "DAW POST-COMPACTION: re-read the orchestrator and .daw-state.json before answering."\n'
              "command -v python3 >/dev/null 2>&1 || exit 0")),
    ("the state file is recognised by the name it was written under, not by what it resolves to",
         edit("daw/scripts/validate-transition.py",
              "    if state_real in targets and writing:",
              "    if state_real in lexicals and writing:")),
    ("the sealed set loses Gemini's hooks directory",
         edit("daw/scripts/validate-transition.py",
              '    ".gemini/hooks/daw/", ".github/hooks/", ".opencode/plugins/",',
              '    ".github/hooks/", ".opencode/plugins/",')),
    ("package.json points at a daw.js that moved",
         edit("package.json",
              '"main": "adapters/opencode/plugin/daw.js"',
              '"main": "adapters/opencode/daw.js"')),
    ("a skill is left with its frontmatter `name` different from its directory",
         edit("skills/daw-create-adr/SKILL.md",
              "name: daw-create-adr", "name: create-adr")),
    ("the attribution trailer is only searched for at the start of the message, not line by line",
         edit("scripts/check_commits.py",
              'TRAILER = re.compile(r"^(?:AI-assisted|AI-full):\\s*yes\\s*$", re.M | re.I)',
              'TRAILER = re.compile(r"^(?:AI-assisted|AI-full):\\s*yes\\s*$", re.I)')),
    ("the corrective loop returns to VERIFY with the gates it had invalidated",
         multi(  # ← a primitive that does not exist in mutate.py today
           json_edit("daw/rules/transition-graph.json",
                     lambda d: d["tiers"]["FEATURE"]["VERIFY->CODE"].pop("clears", None)),
           edit("daw/scripts/transition.py",
                "        for gate in clear_gates:\n            merged.pop(gate, None)\n",
                ""))),
    ("the missing-headings notice prints the user's AGENTS.md into the installer's output",
         edit("install.sh",
              '    echo "  ⚠ AGENTS.md              is missing headings the method reads:"',
              '    echo "  ⚠ AGENTS.md              is missing headings the method reads; it has:"\n'
              "    grep '^##' \"$TARGET/AGENTS.md\" || true")),
    ("the boot line goes back to naming a relative .daw/orchestrator.md",
         edit("daw/scripts/session-boot.py",
              '\n    orch = os.path.join(method, "orchestrator.md")',
              '\n    orch = ".daw/orchestrator.md"')),
    ("the AGENTS.md template stops applying exactly once: -f turns into -d and every AGENTS.md is flattened",
         edit("install.sh",
              'if [ -f "$TARGET/AGENTS.md" ]; then',
              'if [ -d "$TARGET/AGENTS.md" ]; then')),
    ("the seal over DAW's own machinery stops refusing, in the one phase where nothing else does",
     edit("daw/scripts/validate-transition.py",
          "    if rel == INSTALL_MANIFEST:", "    if False:")),
    # The four the ledger still owed.
    ("the PRD validator skill stops naming the rule it is the only one that applies",
     # The header now names a range (F-PRD-01 to F-PRD-10), so the literal
     # F-PRD-09 lives only in the catalog row.
     edit("skills/daw-validate-prd/SKILL.md",
          "| F-PRD-09 | An AC matches none of the five EARS patterns",
          "| F-PRD-XX | An AC matches none of the five EARS patterns")),
    ("the PRD template goes back to acceptance criteria in prose the validator cannot match",
     # All FOUR occurrences: the check asks whether the word is in the file,
     # and three examples plus a note about the language keep it alive even
     # when the template stops emitting the form. Another defense by repetition.
     multi(
         edit("daw/LEGACY-PRD.md",
              "- AC-01 (FR-01): WHEN [trigger], THE [system] SHALL [response].",
              "- AC-01 (FR-01): when [trigger] the [system] does [response]."),
         edit("daw/LEGACY-PRD.md",
              "- AC-02 (FR-01): IF [failure or misuse], THEN THE [system] SHALL [response].",
              "- AC-02 (FR-01): if [failure or misuse] the [system] does [response]."),
         edit("daw/LEGACY-PRD.md",
              "- AC-03 (FR-02): WHILE [state], THE [system] SHALL [response].",
              "- AC-03 (FR-02): while [state] the [system] does [response]."),
         edit("daw/LEGACY-PRD.md",
              "`IF … THEN`, `SHALL`)", "`IF … THEN`)"))),
    ("the context check goes back to being able to block over somebody else's stack",
     multi(
         # Two sentences satisfy the same `grep`, so a single edit is covered
         # by the other one: the class of defect `multi` exists for.
         edit("skills/daw-context-check/SKILL.md",
              "commands DAW would otherwise run wrong. Never blocks.",
              "commands DAW would otherwise run wrong."),
         edit("skills/daw-context-check/SKILL.md",
              "it **never blocks**", "it reports"),
         edit("skills/daw-context-check/SKILL.md",
              "**It never sets a gate and never blocks a",
              "**It reports what it finds. It may set a gate and block a"))),
    ("the context check stops being a skill, so nobody reads a repo's own commands",
     delete("skills/daw-context-check")),
    ("nothing tells the model to write source with the write tool rather than the shell",
     edit("daw/orchestrator.md",
          "5. Am I writing product source? → **With `Write` or `Edit`, never with a shell command.**",
          "5. Am I writing product source? → however is convenient.")),
    ("the file the router loads every turn stops saying what a history entry carries",
     multi(
         # It says it twice — the declared shape and the sentence that follows
         # it — so a single edit is covered by the other one.
         edit("daw/orchestrator.md",
              "**Shape:** `{timestamp, from, to, action, ticket,\n   tier}`",
              "**Shape:** `{timestamp, from, to, action}`"),
         edit("daw/orchestrator.md", "and `ticket`/`tier`", "and the rest"))),
    ("a state field stops being recovered at boot, so a compaction forgets it",
     edit("daw/orchestrator.md",
          "`title`, `tracker`, `autonomy`, `block`, `discovery`",
          "`title`, `tracker`, `discovery`")),

    # ── The prose linter's checks, one by one ─────────────────────────────────
    #
    # The suite has ONE check for all of `lint_method.py` ("the method's prose
    # claims something the repo does not support"), so in the kill map its
    # thirty-four `fail()` sites collapse into one: as long as any fault keeps
    # it red, a linter check that stopped finding its target keeps reporting
    # green. Measured by applying each mutation to a copy and reading WHICH
    # message came out: of 34 sites, 16 were triggered by some mutation and 18
    # by none. What follows closes fourteen of those eighteen; the four that
    # remain are in `docs/CHECKS-THAT-CANNOT-FAIL.md` with their reason.
    ("the 🔒 marks vanish from the router, so every Blocked line reads as enforcement",
     multi(*[edit("daw/orchestrator.md", "🔒 ", "") for _ in range(7)])),
    ("the legend that explains 🔒 goes away and the mark becomes decoration",
     edit("daw/orchestrator.md", "**🔒 refused by the hook.**", "**🔒 blocked.**")),
    ("DEFINE blocks source code without marking it as the hook's",
     edit("daw/orchestrator.md",
          "- **Blocked:** 🔒 source code. Specs/fix-plans. Writing outside `docs/daw/prd/`",
          "- **Blocked:** source code. Specs/fix-plans. Writing outside `docs/daw/prd/`")),
    ("the Boot Sequence stops naming the file a new turn recovers from",
     edit("daw/orchestrator.md",
          "1. Read the state where `.daw/scripts/daw_state.py` finds it",
          "1. Load the pipeline state from wherever")),
    ("the template stops shipping a heading the method tells every repo to quote",
     edit("daw/AGENTS.template.md", "## Testing", "## Tests")),
    ("the tier that asks for no gate stops being explained to people",
     multi(edit("docs/METHOD.md", "So there is a tier for deciding to: **`FREE`**.",
                "So there is a tier for deciding to: **`OPEN`**."),
           edit("docs/METHOD.md", "the state are as sealed in `FREE` as anywhere else.",
                "the state are as sealed in `OPEN` as anywhere else."))),
    ("an artifact is written outside the docs/daw/ namespace and the citation follows it",
     edit("daw/rules/define.instructions.md",
          "The skill generates `docs/daw/prd/prd-{ticket}.md`",
          "The skill generates `docs/prd/prd-{ticket}.md`")),
    ("a router routes a phase that appears in no edge of the graph",
     edit("daw/orchestrator.md", "## Router: Phase `PLAN`", "## Router: Phase `REVIEW`")),
    ("the catalog's summary loses its heading and the recount goes quiet",
     edit("daw/rules/validation-rules.instructions.md",
          "## Quantitative Summary", "## Rule Totals")),
    ("a rule family stops being totalled by the summary that counts them",
     edit("daw/rules/validation-rules.instructions.md",
          "| Threat Model | 7 | 2 | 9 |\n", "")),
    ("a summary row is renamed to an area nothing knows how to count",
     edit("daw/rules/validation-rules.instructions.md",
          "| SAST | 19 | 1 | 20 |", "| Static Analysis | 19 | 1 | 20 |")),
    ("the rules README restates a total the catalog does not define",
     edit("daw/rules/README.md", "The 109 validation rules", "The 110 validation rules")),
    ("F-PRD-02 teaches Given/When/Then again, beside F-PRD-09's EARS (#85)",
     edit("daw/rules/validation-rules.instructions.md",
          "its response names an observable, measurable result. Its shape is EARS (F-PRD-09); this rule judges what the shape holds.",
          'It must follow the pattern: "Given [context], when [action], then [measurable result]".')),
    # #99: the PRD's rules on the OpenSpec change DEFINE writes, one fault each.
    ("the change's receipt hashes the proposal alone, so the define gate never opens on it (#99)",
     edit("daw/scripts/validate_prd.py",
          '            proposal_path, "prd", sealed, args.tier, openspec=change, root=root))',
          '            proposal_path, "prd", parsed["proposal"], args.tier, openspec=change, root=root))')),
    ("the define gate stops looking for the ticket's OpenSpec change (#99)",
     edit("daw/scripts/validate-transition.py",
          "        found = _define_change(root, ticket)\n", "        found = None\n")),
    ("F-PRD-01 on a change stops asking for a scenario under each FR (#99)",
     edit("daw/scripts/validate_prd.py",
          'orphans = [r["id"] for r in frs if r["delta"] != "REMOVED" and not r["scenarios"]]',
          'orphans = [r["id"] for r in frs if r["delta"] != "REMOVED" and r["scenarios"] is None]')),
    ("F-PRD-02 on a change lets a THEN that works correctly through (#99)",
     edit("daw/scripts/validate_prd.py",
          '        elif UNMEASURABLE.search(s["then"]):', '        elif False:')),
    ("F-PRD-03 on a change finds the number in the NFR's label again (#99)",
     edit("daw/scripts/validate_prd.py",
          'and not re.search(r"\\d", r["statement"])]', 'and not re.search(r"\\d", r["id"])]')),
    ("F-PRD-04 on a change passes an empty Out of Scope (#99)",
     edit("daw/scripts/validate_prd.py",
          '        if re.search(r"^[ \\t]*[-*]\\s+\\S", sections.get("Out of Scope", ""), re.MULTILINE) \\',
          '        if True or re.search(r"^[ \\t]*[-*]\\s+\\S", sections.get("Out of Scope", ""), re.MULTILINE) \\')),
    ("F-PRD-05 on a change stops seeing an id used twice across capabilities (#99)",
     edit("daw/scripts/validate_prd.py",
          '            problems.append("duplicated " + ", ".join(dupes))', '            pass')),
    ("F-PRD-06 on a change lets should through beside a SHALL (#99)",
     edit("daw/scripts/validate_prd.py",
          '        elif AMBIGUOUS.search(r["statement"]):', '        elif False:')),
    ("F-PRD-06 on a change stops asking for a binding verb (#99)",
     edit("daw/scripts/validate_prd.py",
          '        elif not BINDING.search(r["statement"]):', '        elif False:')),
    ("F-PRD-09 on a change stops judging the scenarios' EARS shape (#99)",
     edit("daw/scripts/validate_prd.py",
          '               for s in scenarios if not EARS.search(s["sentence"])]',
          '               for s in scenarios if False]')),
    ("F-PRD-09 names the ubiquitous pattern whatever the scenario reached for (#99)",
     edit("daw/scripts/validate_prd.py",
          '    return name + (" — it has no "', '    return UBIQUITOUS + (" — it has no "')),
    ("F-PRD-LOOP on a change stops reading the counter in proposal.md's header (#99)",
     edit("daw/scripts/validate_prd.py",
          '    label = "Define loops" if re.search(', '    label = "PRD loops" if re.search(')),
    ("W-PRD-04 on a change goes quiet with no unwanted-behaviour scenario (#99)",
     edit("daw/scripts/validate_prd.py",
          '    if not any(UNWANTED.search(s["sentence"]) for s in scenarios):', '    if False:')),
    ("the change's seal leaves its capability specs out (#99)",
     edit("daw/scripts/daw_receipt.py",
          '                   if not relp.endswith(".validation.md"))',
          '                   if relp.endswith("proposal.md"))')),
    ("the change's seal takes its own validation report in, so every pass breaks it (#99)",
     edit("daw/scripts/daw_receipt.py",
          '                   if not relp.endswith(".validation.md"))', '                   )')),
    ("two OpenSpec changes for one ticket get the first one picked (#99)",
     edit("daw/scripts/daw_change.py", "    if len(found) > 1:\n", "    if False:\n")),
    ("a ticket's change is found by its digits alone, so FEAT-0011's is FEAT-001's (#99)",
     edit("daw/scripts/daw_change.py",
          '    return (ticket or "").strip().lower() + "-"', '    return (ticket or "").strip().lower()')),
    ("the spec's coverage stops reading the change DEFINE wrote (#99)",
     edit("daw/scripts/validate_spec.py",
          "        expected = daw_change.define_change(repo, ticket) if ticket else None",
          "        expected = None")),
    ("F-SPEC-OS-01 takes any change, not the one DEFINE wrote for the ticket (#99)",
     edit("daw/scripts/validate_spec.py",
          "            if expected and change != expected:", "            if False:")),
    ("a change beside a PRD on disk takes over the what the define gate sealed (#99)",
     edit("daw/scripts/daw_change.py",
          '        if os.path.isfile(os.path.join(root, "docs", "daw", "prd",\n'
          '                                       "%s-%s.md" % (stem, ticket))):\n'
          '            return None\n',
          '        pass\n')),
    ("a stray change beside a FIX's RCA takes over its what when the ticket has what: openspec (#101)",
     edit("daw/scripts/daw_change.py",
          '    stems = ("fix",) if what == daw_receipt.WHAT_OPENSPEC else ("prd", "fix")',
          '    stems = () if what == daw_receipt.WHAT_OPENSPEC else ("prd", "fix")')),
    ("F-VER-01 stops reading the change DEFINE wrote (#99)",
     edit("daw/scripts/validate_verify.py",
          "            change = daw_change.define_change(daw_receipt.repo_root(args.report), ticket)",
          "            change = None")),
    ("the change's validation stops telling the model to show the table it just printed (#99)",
     edit("daw/scripts/validate_prd.py",
          '        print("Seals: " + change)\n    print("Show the user this table IN FULL',
          '        print("Seals: " + change)\n    _ = ("Show the user this table IN FULL')),
    ("a phase cites a validation rule the catalog does not define",
     edit("daw/rules/define.instructions.md", "(F-PRD-02, F-PRD-07)", "(F-PRD-02, F-PRD-77)")),
    ("a tier stops being documented in the schema of the file it is written into",
     multi(edit("daw/rules/state.instructions.md", '`"QUICK-FIX"`, ', ""),
           edit("daw/rules/state.instructions.md", "Under a QUICK-FIX opened before the types the two edges",
                "Under the smallest tier the two edges"))),
    ("codex's pre-compact passes an event the compaction table does not name",
     edit("adapters/codex/hooks/pre-compact.sh",
          "--format nested --event PreCompact", "--format nested --event preCompact")),
    # The four below do not break a claim: they make the source it is checked
    # against DISAPPEAR. They are the linter's guards — "the catalog looks
    # empty", "the skill does not exist" — and they are what keeps it from
    # reporting green for having read nothing. Without a fault to light them
    # up, a linter that stopped finding its files says the same thing as one
    # that read them all.
    # `daw-test`, and not just any skill: the check looks at invocations of the
    # form `Skill(skill="…")`, and that is the one CODE invokes that way half a
    # dozen times. Deleting one the prose names only as a slash-command, the
    # fault triggers nothing — measured.
    ("the skill a rule invokes disappears and the prose goes on invoking it",
     delete("skills/daw-test")),
    ("the skill that reports a context file's missing sections disappears",
     delete("skills/daw-context-check")),
    ("the rule catalog disappears, so every cited rule ID has nothing to check against",
     delete("daw/rules/validation-rules.instructions.md")),
    ("an adapter recipe stops being readable JSON, so nothing bridges its context file",
     edit("adapters/claude/adapter.json", '{\n', '{\n  "broken",\n')),
    ("the graph stops defining tiers at all",
     json_edit("daw/rules/transition-graph.json", lambda d: d.pop("tiers", None))),

    ("the compaction table stops being readable, and nothing else documents the envelopes",
     multi(edit("docs/DEVELOPMENT.md",
                "| Claude Code | `PreCompact` | stdout (the runtime rejects a JSON verdict here) |",
                "| Claude Code | `PreCompact` | the tool's own transcript |"),
           edit("docs/DEVELOPMENT.md",
                "| Cursor | `preCompact` | `additional_context` |",
                "| Cursor | `preCompact` | its own field |"),
           # Three rows, not two. OpenCode's makes it into the table for saying
           # `stdout` in passing — "its plugin's stdout reaches the terminal" —
           # so breaking two still left FOUR and the check never reached its
           # threshold. Measured: the mutation went through triggering nothing,
           # which is exactly the fault that looks like coverage and is not.
           edit("docs/DEVELOPMENT.md",
                "its plugin's stdout reaches the terminal",
                "its plugin's output reaches the terminal"))),
    ("a journal line nobody can decode is dropped in silence again",
     edit("daw/scripts/validate-transition.py",
          "    damaged = _journal_undecodable(state_path)",
          "    damaged = 0")),
    ("a FIFO where a record belongs hangs every hook again",
     edit("daw/scripts/validate-transition.py",
          "    for _path in (journal_path(state_path), state_path):\n"
          "        _odd = _not_a_regular_file(_path)\n        if _odd:\n            raise Block(_odd)\n",
          "")),
    ("the mutation count goes back to being pinned nowhere",
     # Anchored to the COMPARISON, not the number: anchored to the number,
     # adding a fault breaks this fault, and what breaks is precisely the
     # verification that no faults were deleted. The only line that has to be
     # written when adding one is its declaration in `scripts/totals.d/`.
     # With `edit_re`, over the PIN. Re-anchoring it to the comparison was a
     # mistake and the run said so: making the comparison trivially true turns
     # the check OFF, and a check turned off puts nothing in red — the fault
     # survived. What has to break is the number, so the check speaks.
     # Since #144 the number is declared in `scripts/totals.d/`, so the pin
     # is the base's `mutations` line.
     edit_re("scripts/totals.d/base.txt", r"^mutations \d+$", "mutations 0",
             "the line of totals.d/base.txt that declares the total of mutations")),
    ("the check total goes back to being unpinned, which used to print as a pass",
     edit_re("scripts/verify_install.sh", r'^EXPECT_CHECKS="\$\(.*\)"$', "EXPECT_CHECKS=0",
             "the line that assigns the total of checks from suite_totals.py")),
    ("the check total becomes a knob the environment can turn again",
     edit_re("scripts/verify_install.sh", r'^EXPECT_CHECKS="\$\((.*)\)"$',
             r'EXPECT_CHECKS="${EXPECT_CHECKS:-$(\1)}"',
             "the line that assigns the total of checks from suite_totals.py")),
    # #144: the totals are declared in `scripts/totals.d/` and added up by
    # `scripts/suite_totals.py`. Each rule of that reader, and each of the
    # suite's assignments from it, has its fault here, and
    # `tests/test_declared_totals.py` names the one that catches it.
    ("the mutation total becomes a knob the environment can turn",
     edit_re("scripts/verify_install.sh", r'^EXPECT_MUTATIONS="\$\((.*)\)"$',
             r'EXPECT_MUTATIONS="${EXPECT_MUTATIONS:-$(\1)}"',
             "the line that assigns the total of mutations from suite_totals.py")),
    ("the unit pins become a knob the environment can turn",
     edit_re("scripts/verify_install.sh", r'^UNITS="\$\((.*)\)"$', r'UNITS="${UNITS:-$(\1)}"',
             "the line that assigns the unit pins from suite_totals.py")),
    ("the declared totals take a number from the environment again",
     edit("scripts/suite_totals.py", '    print("mutations %d" % mutations)\n',
          '    print("mutations %s" % __import__("os").environ.get("EXPECT_MUTATIONS", mutations))\n')),
    ("a declared removal is accepted without its reason",
     edit("scripts/suite_totals.py", "                if not why:\n", "                if False:\n")),
    ("a declared removal is accepted without its name",
     edit("scripts/suite_totals.py", "                if not what:\n", "                if False:\n")),
    ("a file in totals.d named other than base.txt or <issue>.txt is read",
     edit("scripts/suite_totals.py", "    if stray:\n", "    if False:\n")),
    ("the issues' declarations are ignored, and only base.txt is summed",
     edit("scripts/suite_totals.py", '    return ["base.txt"] + issues\n', '    return ["base.txt"]\n')),
    ("a unit's pin is accepted below zero",
     edit("scripts/suite_totals.py", "        if pins[unit] < 0:\n", "        if False:\n")),
    ("a mutation declared removed is accepted while still in the list",
     edit("scripts/suite_totals.py", "            if what in listed:\n", "            if False:\n")),
    ("the sealed names are judged only after symlinks are followed again",
     edit("daw/scripts/validate-transition.py",
          "        if lexical != target:\n            reason = enforcement_write_denied(lexical, root, phase)\n"
          "            if reason:\n                return reason\n", "")),
    ("a PRD with no acceptance criteria passes as all zero of them again",
     edit("daw/scripts/validate_verify.py", "    elif not acs:", "    elif False:")),
    # #67: a fix-plan is read as a fix-plan, and only a FIX with no PRD is
    # spared the AC check.
    ("a fix-plan goes back to being read as a spec, and every correct FIX is refused",
     edit("daw/scripts/validate_verify.py",
          '    is_fix = rules == "FIX" or bool(',
          '    is_fix = False and bool(')),
    ("every plan is read as a fix-plan, and a FEATURE spec is no longer asked for its blocks",
     edit("daw/scripts/validate_verify.py",
          '    is_fix = rules == "FIX" or bool(',
          '    is_fix = True or bool(')),
    ("VERIFY's rule lets a PASSED receipt stand in for the independent review again",
     edit("daw/rules/verify.instructions.md",
          "This independent review is owed by every ticket\nthat owes VERIFY, a BUG included, and a PASSED receipt does not replace it",
          "This independent review is optional once a PASSED\nreceipt is written")),
    ("the verify skill lets a PASSED receipt stand in for the independent review again",
     edit("skills/daw-verify-module/SKILL.md",
          "That review is owed by every ticket that owes VERIFY, a BUG included, and a\nPASSED receipt does not replace it",
          "That review is optional once a PASSED receipt is\nwritten")),
    ("a FIX skips the AC check even when its PRD exists",
     edit("daw/scripts/validate_verify.py",
          '    if rules == "FIX" and not prd_path and not change and not what_error:',
          '    if rules == "FIX" and not change and not what_error:')),
    ("a FEATURE whose spec resolved to a fix-plan is spared its PRD",
     edit("daw/scripts/validate_verify.py",
          '    if rules == "FIX" and not prd_path and not change and not what_error:',
          "    if is_fix and not prd_path and not change and not what_error:")),
    ("a fix-plan step the report never names passes as done",
     edit("daw/scripts/validate_verify.py",
          "        if undone:\n", "        if False:\n")),
    ("a fix-plan step or test the report marks failing passes as done",
     edit("daw/scripts/validate_verify.py",
          "        if any(FAILING.search(ln) for ln in hits):",
          "        if False:")),
    ("a fix-plan with no steps passes as all zero of them done",
     edit("daw/scripts/validate_verify.py", "    if not steps:", "    if False:")),
    ("a test a fix-plan promises passes while absent from the report",
     edit("daw/scripts/validate_verify.py",
          '    if absent:\n        fail("F-VER-06", f"test promised by the fix-plan',
          '    if False:\n        fail("F-VER-06", f"test promised by the fix-plan')),
    ("a fix-plan's described test is no longer looked for by its position",
     edit("daw/scripts/validate_verify.py",
          '            why = verdict(re.compile(r"\\b%s\\b" % key.replace(" ", r"\\s*"), re.IGNORECASE))',
          "            why = None")),
    ("a fix-plan that promises no test passes as all zero reported",
     edit("daw/scripts/validate_verify.py", "    if not tests:", "    if False:")),
    ("a fix-plan step is matched inside a longer number again",
     edit("daw/scripts/validate_verify.py",
          '            why = verdict(re.compile(r"\\b(?:step|paso)\\s*%s\\b" % s, re.IGNORECASE))',
          '            why = verdict(re.compile(r"\\b(?:step|paso)\\s*%s" % s, re.IGNORECASE))')),
    ("a verdict can be checked against another ticket's documents again",
     edit("daw/scripts/validate_verify.py",
          '    _ticket = re.match(r"verify-(.+)\\.md$", os.path.basename(args.report))',
          "    _ticket = None")),
    ("a gate can be claimed from any phase again, in any order",
     edit("daw/scripts/validate-transition.py",
          "    _check_gate_owner(old_state, new_state, graph, appended)\n", "")),
    ("a state truncated to zero bytes reads as a fresh IDLE again",
     edit("daw/scripts/validate-transition.py",
          "    if not text.strip():\n        # Zero bytes is not garbage and it is not absence",
          "    if False:\n        # Zero bytes is not garbage and it is not absence")),
    ("deleting the manifest unseals every hook script again",
     edit("daw/scripts/validate-transition.py",
          "    elif any(rel.startswith(p) for p in PROTECTED_WIRING_DIRS):\n"
          '        what = "where DAW\'s hooks are installed for this tool"\n', "")),
    ("a missing manifest goes back to reading as a repo DAW was never installed into",
     edit("daw/scripts/session-boot.py",
          '        return _no_manifest(type(exc).__name__)', "        return []")),
    ("the method tree drops out of the manifest, and no shell edit to it is ever reported",
     edit("scripts/install_target.py",
          "\n    record_method(args.target, manifest)\n", "\n")),
    ("the method root stops reaching the gate, so a plugin install seals nothing",
     edit("adapters/claude/hooks/validate-state-transition.sh",
          '  --repo "${CLAUDE_PROJECT_DIR}" \\\n  --method "$DAW"',
          '  --repo "${CLAUDE_PROJECT_DIR}"')),
    ("a write to the method itself is judged only when the method is inside the repo",
     edit("daw/scripts/validate-transition.py",
          "        denied = _method_write_denied(target, method, repo)", "        denied = None")),
    ("`mkdir .daw` picks the method again, and every Claude hook bows out",
     edit("adapters/claude/hooks/lib/guard.sh",
          '  if [ -f "${CLAUDE_PROJECT_DIR:-}/.daw/scripts/hook-gate.py" ]; then',
          '  if [ -d "${CLAUDE_PROJECT_DIR:-}/.daw" ]; then')),
    ("--tier goes back to accepting any string at all",
     edit("daw/scripts/validate_prd.py",
          'ap.add_argument("--tier", default="FEATURE", choices=daw_receipt.TIERS)',
          'ap.add_argument("--tier", default="FEATURE")')),
    ("the receipt stops recording which rules earned it",
     edit("daw/scripts/daw_receipt.py",
          '    if tier:\n        body += "tier: %s\\n" % tier', "    pass")),
    ("the gate stops asking whether the receipt's tier is the ticket's tier",
     edit("daw/scripts/validate-transition.py",
          '        if stamped and state.get("tier") and stamped != state.get("tier"):',
          "        if False:")),
    ("a write may drop the tier again, and the next one sets whatever it likes",
     edit("daw/scripts/validate-transition.py",
          "    if old_tier and raw_new is None and not reaching_idle and not in_classify:",
          "    if False:")),
    ("the ❌ every verify report is told to write goes back to being unmatchable",
     edit("daw/scripts/validate_verify.py",
          "FAILING = re.compile(r\"(?:\\b(?:fail|failed|falla|fallo|fallido|error)\\b|❌|✗|✘)\", re.IGNORECASE)",
          "FAILING = re.compile(r\"\\b(fail|failed|falla|fallo|fallido|error|❌)\\b\", re.IGNORECASE)")),
    ("an upgrade goes back to calling every unknown wiring file DAW's own",
     edit("scripts/install_target.py",
          "    had_manifest = (any(isinstance(k, str) and k.startswith(args.id + \":\") for k in manifest)\n"
          "                    and not recorded_wiring)",
          "    had_manifest = any(isinstance(k, str) and k.startswith(args.id + \":\") for k in manifest)")),
    ("an upgrade goes back to stacking the renamed hook beside the block it replaces",
     edit("scripts/install_target.py",
          "                for b in stale:\n                    cur.remove(b)\n", "")),
    ("the uninstall goes back to leaving an older version's block wired to a deleted script",
     edit("scripts/uninstall_repo.py",
          "                    and not _names_installed_file(b, manifest, target)", "")),
    ("the QUICK-FIX gate goes back to counting the four labels as a fix-brief",
     edit("daw/scripts/validate_prd.py",
          "        unwritten = [s for s in FIX_BRIEF_SECTIONS\n"
          "                     if s not in missing and _unfilled(_after_label(text, s))]",
          "        unwritten = []")),
    ("the PRD template goes back to teaching prose where the rule counts items",
     edit("skills/daw-create-prd/SKILL.md",
          "- [what is explicitly NOT included, one item per line]",
          "[What is explicitly NOT included]")),
    ("the PRD template goes back to an acceptance criterion the validator refuses",
     edit("daw/LEGACY-PRD.md",
          "- AC-03 (FR-02): WHILE [state], THE [system] SHALL [response].",
          "- AC-03 (FR-02): ...")),
    ("the eject skill goes back to ordering a write its own enforcement refuses",
     edit("skills/daw-eject/SKILL.md",
          '   bash "${CLAUDE_PLUGIN_ROOT}/install.sh" . --method-only',
          "   (copy the method into .daw/ yourself)")),
    ("the ejected method stops being recorded, so no drift check can see it change",
     edit("scripts/install_target.py",
          "        record_method(args.target, manifest)\n        save_manifest(args.target, manifest)\n"
          '        print("  ✓ .daw/                  recorded in the manifest")',
          '        print("  ✓ .daw/                  recorded in the manifest")')),
    ("an agent spawned to judge is handed a tool that edits what it judges",
     edit("agents/daw-sec-auditor.md", "tools: Read, Grep, Glob, Bash",
          "tools: Read, Write, Grep, Glob, Bash")),
    ("the runner stops asking the suite to stop early, and pays a full pass per fault",
     edit("scripts/mutate.py",
          '    if stop:\n        env["DAW_STOP_ON_FIRST_FAILURE"] = "1"\n',
          '    if False:\n        env["DAW_STOP_ON_FIRST_FAILURE"] = "1"\n', last=True)),
    ("a change to how a fault is judged narrows the mutation run instead of running it whole",
     edit("scripts/mutate.py",
          '        return everything\n',
          '        pass\n', last=True)),
    ("a change that names no fault reports it as a run instead of saying it injected nothing",
     edit("scripts/mutate.py",
          '        print("No fault can answer differently after this change, so this run injects nothing. "',
          '        (lambda *a: None)("No fault can answer differently after this change, so this run injects nothing. "', last=True)),
    ("the empty-selection probe goes back to killing one process and orphaning its tree",
     edit("scripts/verify_install.sh", "                            start_new_session=True)", "                            )")),
    ("a router stops marking which half of its Blocked line the hook actually refuses",
     edit("scripts/lint_method.py", "    check_blocked_marks_enforcement(root)\n", "")),
    ("the context template ships a section the check for missing sections never looks for",
     edit("scripts/lint_method.py", "    check_template_sections_known(root)\n", "")),
    ("the coverage floor goes back to being sourced from a section the template does not ship",
     edit("daw/AGENTS.template.md", "## Testing\n", "## Testing (unused)\n")),
    ("the install stops asking whether the paths it needs are free, and crashes halfway in",
     edit("install.sh",
          '  python3 "$SELF/scripts/install_target.py" --self "$SELF" --target "$TARGET" --id "$t" --preflight || exit 1\n',
          "")),
    ("the untraced-block warning is deleted outright and nothing goes red",
     edit("daw/scripts/validate_spec.py",
          '        warn("W-SPEC-01", f"block referencing no FR — enabler or gold-plating?: {\', \'.join(no_fr)}")',
          "        pass")),
    ("the missing-lint warning is deleted outright and nothing goes red",
     edit("daw/scripts/validate_tests.py",
          '        warn("W-TEST-01", "no lint or type-check result reported; VERIFY will ask for it (F-VER-05)")',
          "        pass")),
    ("codex stops watching the shell, so a state rewritten behind the gate is never caught",
     edit("adapters/codex/hooks.json", '"matcher": "apply_patch|Edit|Write|Bash"',
          '"matcher": "apply_patch|Edit|Write"')),
    ("gemini stops matching one of its two write verbs",
     edit("adapters/gemini/settings.json", '"matcher": "write_file|replace"',
          '"matcher": "write_file"')),
    ("the history goes back to accepting an entry dated before the one above it",
     edit("daw/scripts/validate-transition.py",
          '        if _last and entry["timestamp"] < _last:',
          "        if False:")),
    ("the field extractor goes back to a pattern whitespace can hang", 
     edit("daw/scripts/validate_tests.py",
          r'rf"^[ \t]*(?:[-*][ \t]*)?\|?[ \t]*\*{{0,2}}{name}\*{{0,2}}[ \t]*[:|][ \t]*(.+?)[ \t]*\|?[ \t]*$"',
          r'rf"^\s*(?:[-*]\s*)?\|?\s*\*{{0,2}}{name}\*{{0,2}}\s*[:|]\s*(.+?)\s*\|?\s*$"')),
    ("the fast layer over the enforcement core stops being run, so it rots unnoticed",
     edit("scripts/verify_install.sh",
          '  PYTEST_OUT="$(ask_shards --run-tests "$1" --record "${WORK:-}/parts.txt" 2>&1)"',
          '  PYTEST_OUT="$(true)"')),
    ("a run that owes evidence and names no ticket is read as owing nothing again",
     edit("daw/scripts/validate-transition.py",
          '            raise Block(\n                "this run takes %d transition(s) that owe evidence',
          '            pass\n        if False:\n            raise Block(\n                "this run takes %d transition(s) that owe evidence')),
    ("a pause invented in the state file is enough to resume into any phase again",
     edit("daw/scripts/validate-transition.py",
          "            if state_path:\n                _resume_needs_a_recorded_pause(state_path, entry, dst)",
          "            if False:\n                _resume_needs_a_recorded_pause(state_path, entry, dst)")),
    ("the plugin seal shrinks back to the method, leaving the hook that runs the gate writable",
     edit("daw/scripts/validate-transition.py",
          "        if outside:\n            # The plugin root:",
          "        if False:\n            # The plugin root:")),
    ("a tier can be added to the graph and explained nowhere",
     edit("scripts/lint_method.py", "        check_tiers_documented(root, where, version)\n", "")),
    # The mutations job's timeout, the only 75 in the file: a shard of it is
    # planned at twenty-four minutes, which is over two thirds of 30. The kill
    # map's own limit has its faults beside its plan's, below.
    ("the shard timeout goes back under what a shard actually takes",
     edit(".github/workflows/mutations.yml",
          '    timeout-minutes: 180',
          '    timeout-minutes: 30')),
    # It used to be `\bdos\b` against `dos\b`, and nothing kills it:
    # `_entry_after` already requires the match to BE the label, so the boundary
    # became redundant when the position guard arrived. A fault no check can see
    # does not measure a defense — it measures that there were two. This is the
    # one left alive, and it covers all six categories, not just the one ending
    # in `dos`.
    ("a category word inside somebody else's sentence answers for the category again",
     edit("daw/scripts/validate_threat.py",
          '        if m and re.fullmatch(r"[\\s*_`\\-\u2014\u2013|>]*", ln[:m.start()]):',
          '        if m:')),
    ("the threat validator goes back to counting a bracketed placeholder as an answer",
     edit("daw/scripts/validate_threat.py",
          '    return not re.search(r"[0-9A-Za-z\u00c0-\u00ff]", re.sub(r"\\[[^\\[\\]]*\\]", "", v))',
          "    return False")),
    ("the encryption rule goes back to reading two sections and believing a denial",
     edit("daw/scripts/validate_threat.py",
          "            elif not _states_control(text, pat):",
          "            elif not pat.search(data_body + risk_body):")),
    ("the lexical reading stops anchoring on a root written through a symlink of its own",
     edit("daw/scripts/validate-transition.py",
          "    if path == root or path.startswith(root + os.sep):\n        return path\n    parts = path.split(os.sep)",
          "    return path\n    parts = path.split(os.sep)")),
    ("nothing counts the catalog's rules against the summary that claims to total them",
     edit("scripts/lint_method.py", "    check_rule_counts(root)\n", "")),
    ("a rule range in backticks — the only shape the method uses — goes unread again",
     edit("scripts/lint_method.py",
          r'for m in re.finditer(r"\b([FW]-[A-Z]+)-0*1`?\s+to\s+`?\1-(\d+)\b", body):',
          r'for m in re.finditer(r"\b([FW]-[A-Z]+)-0*1\s+to\s+\1-(\d+)\b", body):')),
    ("the SAST receipt stops recording the clock its suppressions were aged against",
     edit("daw/scripts/validate_sast.py",
          "        print(daw_receipt.receipt_line(args.report, \"sast\", text, args.tier, "
          "asof=today.isoformat()))",
          "        print(daw_receipt.receipt_line(args.report, \"sast\", text, args.tier))")),
    ("the gate stops asking which day the receipt was earned against",
     edit("daw/scripts/validate-transition.py",
          "        if asof and asof != today and not ASOF_RECHECKED:", "        if False:")),
    ("the write gate stops refreshing the marker, so a long session expires under five of six tools",
     edit("daw/scripts/hook-gate.py",
          '    _touch_marker(args.repo, event.get("session_id") or event.get("sessionId"))\n', "")),
    ("the demand check goes back to guarding itself with a list literal that is always true",
     edit("scripts/verify_install.sh", "assert not skipped, (", "assert True or not skipped, (")),
    ("two entries injecting one edit stop being reported, and the denominator grows for free",
     edit("scripts/mutate.py", "        if probe in first:", "        if False:", last=True)),
    ("--check-anchors asks only the first piece of a multi(), so a later piece that moved passes (#202)",
     edit("scripts/mutate.py",
          '        for probe in getattr(mutate, "probes", None) or [getattr(mutate, "probe", None)]:',
          '        for probe in [getattr(mutate, "probe", None)]:', last=True)),
    ("the fix-plan template goes back to teaching prose where the validator counts a list",
     edit("skills/daw-create-spec/SKILL.md",
          "- [error condition] — [the code, the message, and what the caller does about it]",
          "[Which errors can occur with this change, and how they are handled.]")),
    ("the worked fix-plan documents its errors in prose, which reads to the validator as none",
     edit("skills/daw-create-spec/SKILL.md",
          "- The file cannot be read — `ConfigUnreadable` naming the path; the caller falls back to defaults\n"
          "  and logs once.\n- The file is not valid UTF-8 — the same error, with the byte offset; the fallback is the same.",
          "The file cannot be read (`ConfigUnreadable` naming the path) or is not valid UTF-8 (the same\n"
          "error, with the byte offset); either way the caller falls back to defaults and logs once.")),
    ("the refusal on an edge to IDLE goes back to prescribing gates the edge never asks for",
     edit("daw/scripts/transition.py", '            owed = _asked\n',
          '            owed = ["commit", "pr"]\n')),
    ("a paused ticket at IDLE is told again that reclassifying is its only way out",
     edit("daw/scripts/transition.py",
          '            paused_at = vt._paused_at(history, len(history), old_state.get("ticket"))',
          "            paused_at = None")),
    ("rule ranges go back to being read in the rule files and not in the skills that run them",
     edit("scripts/lint_method.py",
          "    for path in method_prose(root):\n        body = read(path)\n"
          "        # Only ranges that START at 01.",
          "    for path in sorted(glob.glob(os.path.join(root, \"daw/**/*.md\"), recursive=True)):\n"
          "        body = read(path)\n        # Only ranges that START at 01.")),
    # ── Ronda 6 ─────────────────────────────────────────────────────────────
    ("a block with no error conditions of its own has nowhere to say so again",
     edit("daw/scripts/validate_spec.py",
          "        if len(errors) == 1 and NO_ERRORS.search(errors[0]):",
          "        if False:")),
    ("the declaration of absence becomes a magic word any block can claim",
     edit("daw/scripts/validate_spec.py",
          "            if INPUT_SURFACE.search(surface) or SCHEMA.search(surface):\n"
          "                no_errors.append(f\"{label} (declares no error conditions, yet it takes input \"",
          "            if False:\n"
          "                no_errors.append(f\"{label} (declares no error conditions, yet it takes input \"")),
    ("the promised tests go back to being read from the whole spec, paths and all",
     edit("daw/scripts/validate_verify.py",
          "    for body in _required_tests_parts(spec_text):",
          "    for body in [spec_text]:")),
    ("the approved spec stays writable from the phase that implements it",
     edit("daw/scripts/validate-transition.py",
          "        reason = sealed_artifact_denied(target, root, disk)\n"
          "        if reason:\n            return reason\n", "")),
    ("the seal stops asking whether the gate is standing, and locks the phase that writes it",
     edit("daw/scripts/validate-transition.py",
          "        if not gates.get(gate):\n"
          "            continue                                 # not earned yet",
          "        if False:\n"
          "            continue                                 # not earned yet")),
    ("the per-response arrow limit goes back to being stated as universal",
     edit("daw/orchestrator.md",
          "**One arrow\n  per RESPONSE** is `step-by-step` only.",
          "**One arrow\n  per RESPONSE** holds either way.")),
    ("the autonomy section stops naming the guard that exempts `minimal`",
     edit("daw/orchestrator.md",
          "hook agrees — `second_arrow_in_one_turn` exempts this mode",
          "hook agrees — the enforcement exempts this mode")),
    ("CLASSIFY goes back to reading as an exit that waits in every mode",
     edit("daw/rules/classify.instructions.md",
          '> **Under `autonomy: "autopilot"` this arrow does not wait.** The mode was chosen\n',
          "")),
    ("the banner's arrow limit goes back to naming no autonomy mode at all",
     edit("daw/orchestrator.md",
          "**And under `step-by-step` it promises at most ONE arrow.** There the hook lands",
          "**And it promises at most ONE arrow.** The hook lands")),
    ("regenerating the ledger goes back to keeping one line of each written reason",
     edit("scripts/lint_kill_map.py",
          r'    m = re.search(r"^- \[ \] `%s`\n((?:[ \t]+.*(?:\n|$))*)" % re.escape(name), old, re.M)'
          "\n"
          r'    return m.group(1).rstrip("\n") if m else ""',
          r'    m = re.search(r"^- \[ \] `%s`\n( +.*)$" % re.escape(name), old, re.M)'
          "\n"
          r'    return m.group(1) if m else ""')),
    ("the split index goes back to handing out criteria its own count never declared",
     edit("daw/scripts/validate_prd.py",
          "            extra = sorted(set(taken) - want)",
          "            extra = []")),
    ("the split receipt goes back to vouching for where the criteria came from",
     edit("daw/scripts/validate_prd.py",
          'f"the {len(taken)} acceptance criteria the index puts up are "',
          'f"the {len(taken)} acceptance criteria of the original are "')),
    ("the loop back to DEFINE goes back to asking permission to correct a known defect",
     edit("daw/rules/plan.instructions.md",
          "   │  The PRD is DEFINE's to change, so that is where this    │",
          "   │  Do we proceed with the corrective loop?                 │")),
    ("going back a phase stops being described as the mandatory move it is",
     edit("daw/rules/state.instructions.md",
          '**Under `step-by-step`, the question comes BEFORE the edge.** A backward edge exists because something\nalready approved turned out to be wrong — and what there is to ask is never permission to correct\na known defect (that is a rubber stamp; the corrective loop is mandatory everywhere the catalog\ndescribes one, `validation-rules.instructions.md` §2) but the decision that MOTIVATES the\ncorrection: which of two contradicting stacks stands, whether the too-big scope splits, the answer\nnobody wrote down. Measured on a live run: the helper took `PLAN→DEFINE` first and asked which\nstack should prevail after, so a user answering "neither — drop the ticket" would have answered\ninto a phase already re-entered and a gate already spent. Where such a decision exists, announce\nthe reason, put the question to the user, and take the edge WITH their answer in hand. Where\nnothing is theirs to decide before the fix — CODE finding a block that names the wrong file has no\nquestion in it, only a correction (`code.instructions.md` § When the spec is the thing that is\nwrong) — announce with the flag up and go; inventing a question there is the rubber stamp again.\nUnder `autopilot` the pause goes away like every other arrow\'s, and the move is announced with its\nreason.\n\n**The lane is enforced, not promised — through a file.** Before taking a backward edge under\n`step-by-step`, write its reason to `.daw-work/goback-proposal.txt`, naming the edge and opening with\nthe lane: `correction: <the defect a validator or review named>`, or `ask: <the question>`. A\n`correction:` announces and goes, with the file as its durable record. An `ask:` is held by the\nhook until the sealed copy of that exact question matches — which can only be true if it was on\nscreen before the user answered — so executing the loop first and asking after now bounces instead\nof landing (this paragraph alone did not stop it; the fix that introduced it touched only prose,\nand a later run took the edge first anyway). Where no turn hook is wired, the gate stands down and\nsays so here rather than reading as coverage. In both modes what waits at the far end is unchanged:\nthe corrected artifact re-earning the gate the edge just cleared, from a banner that says where it\ncame back from — an approval\nthat does not know it is a re-approval is the same rubber stamp one document later.\n\n',
          "")),
    # The twin of the fault above, which only touched the update message: the
    # suite's `case` has three arms and the third — the one that says the run
    # announced itself in neither of the two ways — was triggered by nothing.
    # The book of checks asked for it, out loud, the first time its job ran
    # outside a manual dispatch.
    ("the installer stops saying that it is installing, on the first run",
     edit("install.sh",
          '  echo "  DAW is installing into: $TARGET"',
          '  echo "  DAW: $TARGET"')),
    ("the ledger goes back to being compared only when somebody asks for it",
     edit(".github/workflows/mutations.yml",
          '    name: does the ledger still describe the suite?\n    runs-on',
          "    name: does the ledger still describe the suite?\n    if: github.event_name == 'workflow_dispatch'\n    runs-on")),
    ("the runs of tests/ under load get a limit that a round of them does not fit under",
     edit(".github/workflows/mutations.yml",
          '    timeout-minutes: 45',
          '    timeout-minutes: 12')),
    # …and the other half: the limit is written in two places, and each one put
    # back alone is a fault (#227).
    ("the plan goes back to a 90-minute limit the workflow no longer has",
     edit("scripts/mutate.py",
          'JOB_LIMIT_MINUTES = 180',
          'JOB_LIMIT_MINUTES = 90', last=True)),
    # What a shard costs is read from the measured minutes of what its faults'
    # catchers run, baselines included, and aims at two thirds of the job's limit
    # at most (#181, #233). tests/test_shard_plan.py.
    ("the plan prices its Linux shards in macOS minutes",
     edit("scripts/mutate.py",
          'MACOS_TO_LINUX = 4',
          'MACOS_TO_LINUX = 1', last=True)),
    ("the plan aims a shard at its whole limit, not two thirds of it",
     edit("scripts/mutate.py",
          'SHARD_TARGETS = (30, JOB_LIMIT_MINUTES * 2 // 3)',
          'SHARD_TARGETS = (30, JOB_LIMIT_MINUTES)', last=True)),
    ("the plan forgets the baselines a shard pays",
     edit("scripts/mutate.py",
          '        new = set(keys) - self.baselines\n',
          '        new = set()\n', last=True)),
    ("a line whose catcher stayed green beside a red one is not named",
     edit("scripts/mutate.py",
          '        for c in v.stale:\n',
          '        for c in []:\n', last=True)),
    ("a line whose catcher stayed green beside a red one undoes the kill",
     edit("scripts/mutate.py",
          '        if red:\n            return Verdict(True',
          '        if red and not green:\n            return Verdict(True', last=True)),
    ("a catcher with no measured cost is planned as free",
     edit("scripts/mutate.py",
          '                macos = self.shards.item_cost(kind, name, self.costs, self.notes)',
          '                macos = self.costs[kind].get(name, 0)', last=True)),
    ("the installer pasted from a URL goes back to not finding itself",
     edit("install.sh",
          'if ! { [ -f "$SELF/.claude-plugin/plugin.json" ]',
          'if false && { [ -f "$SELF/.claude-plugin/plugin.json" ]')),
    ("preguntar vuelve a depender de stdin y no de la terminal",
     edit("install.sh",
          'have_tty() { { : < /dev/tty; } 2>/dev/null; }',
          'have_tty() { [ -t 0 ]; }')),

    # ── The five the installer's own prose was hiding ───────────────────────
    #
    # Four of them were found by reading the code against what it printed, and
    # one by running it: a plugin install at project scope leaves a file in the
    # repo the banner swore was untouched.
    ("the plugin banner stops saying the install covers the whole profile",
     edit("install.sh",
          '  echo "  plugin store, installed to YOUR profile: every repo you open gets the"',
          '  echo "  plugin store, for the repos where you activate it, one at a time, and"')),
    ("the runtime's gitignore list drops the scratch directory again, so a plugin-only install leaks the drafted commit message",
     edit("daw/scripts/session-boot.py",
          '                     ".daw-work/", ".daw-journal.jsonl", ".daw/**/__pycache__/")',
          '                     ".daw-journal.jsonl", ".daw/**/__pycache__/")')),
    ("this repository stops ignoring one of the runtime paths it tells every other repo to ignore",
     edit(".gitignore", "\n.daw-journal.jsonl\n", "\n")),
    ("plugin capability goes back to a list of tool names typed into the installer",
     edit("install.sh",
          'PLUGIN_CAPABLE=" "\nfor _a in "${AVAILABLE[@]}"; do\n'
          '  [ "$(plugin_install_of "$_a")" = "true" ] && PLUGIN_CAPABLE="${PLUGIN_CAPABLE}${_a} "\ndone\nunset _a',
          'PLUGIN_CAPABLE=" claude copilot opencode "')),
    ("the installer offers a draft pull request again, and opens one nobody can merge",
     edit("install.sh",
          'printf "  Push %s and open a PR? [y/N] "',
          'printf "  Push %s and open a draft PR? [y/N] "')),
    # ── Copilot, medido de punta a punta por primera vez ────────────────────
    ("the eval runner loses its Copilot profile, and the one adapter never measured stays unmeasured",
     edit("evals/runner.py",
          '    "copilot": {\n        # `-p` is the headless entry point',
          '    "_copilot": {\n        # `-p` is the headless entry point')),
    ("a Copilot eval runs against the operator's own hooks, so the fixture is judged by another machine's wiring",
     edit("evals/runner.py",
          '        missing = [k for k, v in prof["env"].items()\n'
          '                   if any(f"{{{f}}}" in v and not fields[f] for f in fields)]',
          '        missing = []')),
    ("a Copilot turn with no resume id is accepted, and a conversation is measured as a run of first turns",
     edit("evals/runner.py",
          '        if not m:\n            return None, None, ("the run printed no resume id',
          '        if False:\n            return None, None, ("the run printed no resume id')),
    ("the verdict tap stops wrapping Copilot's hooks, so its evals judge blind",
     edit("evals/runner.py",
          "_tap_claude(repo) + _tap_opencode(repo) + _tap_copilot(repo)",
          "_tap_claude(repo) + _tap_opencode(repo)")),
    ("the Copilot eval HOME stops carrying credentials, and an authentication failure reads as a product verdict",
     edit("evals/runner.py",
          '    if not cfg.get("copilotTokens") and not cfg.get("loggedInUsers"):',
          "    if False:")),
    ("a Copilot install that wired no user-level hooks is accepted, and the run reports a clean pass over no gates",
     edit("evals/runner.py",
          '    if target == "copilot" and not (workdir / "home" / ".copilot" / "hooks" / "daw.json").exists():',
          "    if False:")),
    ("the Copilot eval writes its wiring into the operator's real HOME, rewiring every session on the machine",
     edit("evals/runner.py",
          '        env = dict(os.environ, HOME=str(copilot_home(workdir, repo)))',
          "        env = None")),
    ("reading the family needs a working tree on disk again, so a look at a "
     "thousand repos costs a thousand clones",
     edit("daw/scripts/family_impact.py",
          "    sha, files = _forge_read(slug, paths)\n    if sha:",
          "    sha, files = None, \"mutated\"\n    if sha:")),
    ("the report stops saying HOW each member was read, so a stale disk and the "
     "forge make the same claim",
     edit("daw/scripts/family_impact.py",
          '        member["state"] = how',
          '        member["state"] = "read"')),
    ("the sweep records no path for what it found, so no later claim can be "
     "cited and no refresh can compare",
     edit("daw/scripts/family_catalog.py",
          '    return {"files": files, "top_dirs": tops[:40],\n'
          '            "structural_paths": sorted(structural),',
          '    return {"files": files, "top_dirs": tops[:40],\n'
          '            "structural_paths": [],')),
    ("every file counts as structural again, so the refresh filter re-reads "
     "every repo on every commit and filters nothing",
     edit("daw/scripts/family_catalog.py",
          "            if any(frag.lower() in probe.lower() for frag in STRUCTURAL):",
          "            if True:")),
    ("a repo the sweep could not read vanishes from the file, so the "
     "organisation reports smaller in green",
     edit("daw/scripts/family_catalog.py",
          '        report["repos"].append(sweep_repo(slug))',
          '        _f = sweep_repo(slug)\n'
          '        if not _f["unreadable"]:\n'
          '            report["repos"].append(_f)')),
    ("the sweep unpacks an archive that writes outside it again",
     edit("daw/scripts/forge.py",
          "            if not _inside(root, m.name):\n"
          "                return _say(why, ESCAPE)\n",
          "")),
    ("a claim that cites a file nobody read enters the store again",
     edit("daw/scripts/family_catalog.py",
          "            if not _cited(cells[1], paths):",
          "            if False:")),
    ("a swept repo with no row passes, so the store answers over a smaller "
     "organisation in green",
     edit("daw/scripts/family_catalog.py",
          '            problems.append("`%s` was swept and has no row — a store that omits "\n'
          '                            "repos answers over a smaller organisation" % name)',
          "            pass")),
    ("a ficha written against another commit passes as this repo's ficha",
     edit("daw/scripts/family_catalog.py",
          '        if real and stamp.group("sha") != real:',
          "        if False:")),
    ("the admission gate stops at the first problem, so its author walks it "
     "once per defect",
     edit("daw/scripts/family_catalog.py",
          "        for p in problems:\n            print(\"  ✗ %s\" % p, file=sys.stderr)",
          "        print(\"  ✗ %s\" % problems[0], file=sys.stderr)")),
    ("the table's header row is judged as data, so the gate invents a "
     "repository called Repo",
     edit("daw/scripts/family_catalog.py",
          "            if out:\n                out.pop()\n            continue",
          "            continue")),
    ("a new file no row could have cited leaves the row fresh, so a seam added "
     "after the sweep is never seen",
     edit("daw/scripts/family_catalog.py",
          '        added = sorted(p for p, st in files if st in _ADD_DELETE)',
          "        added = []")),
    ("a cited file can move without making its row stale, and the store keeps "
     "answering from a sentence that stopped being true",
     edit("daw/scripts/family_catalog.py",
          "        cited = sorted(moved & ficha_citations(store_dir, name))",
          "        cited = []")),
    ("a comparison the forge could not make reads as fresh, so a failed "
     "freshness check passes for freshness",
     edit("daw/scripts/family_catalog.py",
          '        if why:\n            verdicts.append((name, "stale", why))\n            continue',
          "        if why:\n            pass")),
    ("every moved repo is stale again, so the refresh costs what the first "
     "sweep cost and stops being a refresh",
     edit("daw/scripts/family_catalog.py",
          "        if was and head.startswith(was):",
          "        if False:")),
    ("classification stops reading the store, so the derived rows go back to "
     "being a report nobody consumes",
     edit("daw/scripts/family_impact.py",
          '    store_rows = _store_rows(ws_files.get(STORE_ROWS) or "")',
          "    store_rows = {}")),
    ("a renglón written against an older commit passes as current, and the lag "
     "the analysis is written over becomes invisible",
     edit("daw/scripts/family_impact.py",
          '                member["row_behind"] = bool(',
          '                member["row_behind"] = False and bool(')),
    # ── Where a ticket's time went (#97): the records and the hooks that write
    # them. Each one undone is a report that says something false or nothing.
    ("journal records go back to carrying no moment, so no report can place them",
     edit("daw/scripts/validate-transition.py",
          "        line = dict(line, at=_now_at())",
          "        pass")),
    ("the receipt dedupe compares whole lines again, so every repeat looks new once stamped",
     edit("daw/scripts/daw_receipt.py",
          "            if without_at(last) != without_at(json.loads(line)):",
          "            if tail.strip() != line:")),
    ("a receipt record goes back to carrying no moment",
     edit("daw/scripts/daw_receipt.py",
          '        record["at"] = at\n',
          "        pass\n")),
    ("an edge the helper builds stops naming who took it",
     edit("daw/scripts/transition.py",
          '             "by": _author()}',
          "             }")),
    ("a claim event stops naming who made it",
     edit("daw/scripts/transition.py",
          '                 "by": _author()}',
          "                 }",
          last=True)),
    ("the subagent hook refuses the call it was only meant to time",
     edit("daw/scripts/hook-gate.py",
          "        output = record_subagent(args.state, args.dialect, args.event, raw, args.tool)\n",
          "        output = record_subagent(args.state, args.dialect, args.event, raw, args.tool)\n"
          '        deny(args.dialect, "DAW: subagents are not allowed here")\n')),
    ("the subagent hook stops journaling the run",
     edit("daw/scripts/hook-gate.py",
          "        output = record_subagent(args.state, args.dialect, args.event, raw, args.tool)",
          "        output = None")),
    ("the person's prompt stops writing the turn record, so human wait is never measured",
     edit("daw/scripts/hook-gate.py",
          "        record_turn(args.repo, args.state)",
          "        pass")),
    ("the turn record says the wait ran from a stop whatever the tool saw",
     edit("daw/scripts/hook-gate.py",
          '"idle_since": since, "idle_from": source}',
          '"idle_since": since, "idle_from": "stop"}')),
    ("the end of the agent's turn stops being recorded",
     edit("daw/scripts/hook-gate.py",
          '        mark_activity(args.repo, "stop")',
          "        pass")),
    ("the post hook stops recording the last thing the agent did",
     edit("daw/scripts/hook-gate.py",
          '        mark_activity(args.repo, "last-tool")',
          "        pass")),
    ("the timing hooks write the journal and last-activity in a repo with no pipeline",
     edit("daw/scripts/hook-gate.py",
          '    return (found\n',
          '    return (True or found\n')),
    ("a turn stops consuming the activity it measured, so one wait is counted twice",
     edit("daw/scripts/hook-gate.py",
          "        os.unlink(_last_activity_path(repo))",
          "        pass")),
    ("the session boot stops journaling which tool ran and what it measures",
     edit("daw/scripts/session-boot.py",
          "        record_session(repo, args.tool, args.measures, event)",
          "        pass")),
    ("a figure the tool cannot measure is reported as zero again",
     edit("daw/scripts/daw.py",
          '            row["human_wait"] = NOT_MEASURED\n'
          '            row["agent"] = NOT_MEASURED',
          '            row["human_wait"] = 0\n'
          '            row["agent"] = p["wall"]')),
    ("records with no moment are left out and nobody is told how many",
     edit("daw/scripts/daw.py",
          "                untimed += 1",
          "                pass")),
    ("a wait for the person is no longer counted in the phase it fell in",
     edit("daw/scripts/daw.py",
          '            phases[phase]["human_wait"] += _overlap(a0, a1, t0, t1)',
          '            phases[phase]["human_wait"] += 0')),
    ("Claude Code's Stop hook is unwired, so the wait runs from the last tool call",
     edit("adapters/claude/settings.json",
          '/.claude/hooks/stop.sh',
          '/.claude/hooks/user-turn.sh')),
    ("Claude Code's subagent calls are no longer timed",
     edit("adapters/claude/settings.json",
          '/.claude/hooks/subagent.sh\\" start',
          '/.claude/hooks/enforce.sh\\" start')),
    # The forge layer (#84): every Azure DevOps path in `forge.py`, each one a
    # fault the fake-`az` tests in tests/test_forge.py must catch.
    ("Azure DevOps: a dev.azure.com https remote is no longer recognised, so the gate asks gh "
     "and never gets a verdict",
     edit("daw/scripts/forge.py", '    if host == "dev.azure.com":',
          '    if host == "dev.azure.com.invalid":')),
    ("Azure DevOps: a host matched as a substring, so dev.azure.com.evil.example passes for "
     "Azure DevOps",
     edit("daw/scripts/forge.py", '    if host == "dev.azure.com":',
          '    if "dev.azure.com" in host and "ssh." not in host:')),
    ("Azure DevOps: an ssh.dev.azure.com remote is no longer recognised",
     edit("daw/scripts/forge.py", '    if host in ("ssh.dev.azure.com", "vs-ssh.visualstudio.com"):',
          '    if host in ("vs-ssh.visualstudio.com",):')),
    ("Azure DevOps: a vs-ssh.visualstudio.com remote is no longer recognised",
     edit("daw/scripts/forge.py", '    if host in ("ssh.dev.azure.com", "vs-ssh.visualstudio.com"):',
          '    if host in ("ssh.dev.azure.com",):')),
    ("Azure DevOps: a *.visualstudio.com remote is no longer recognised",
     edit("daw/scripts/forge.py", '    if host.endswith(".visualstudio.com"):',
          '    if host.endswith(".visualstudio.com.invalid"):')),
    ("Azure DevOps: the three-part slug takes the org for the project",
     edit("daw/scripts/forge.py", "        return _azure(org, parts[0], parts[2])",
          "        return _azure(org, org, parts[2])")),
    ("Azure DevOps: a `_git/<repo>` remote, its project named like the repository, is no "
     "longer read",
     edit("daw/scripts/forge.py", '    if len(parts) == 2 and parts[0] == "_git":',
          '    if False:')),
    ("Azure DevOps: `forge: azure` on a mirror no longer reads the coordinates in its path, "
     "so the gate never gets a verdict",
     edit("daw/scripts/forge.py", "        remote = _azure_path(url)", "        remote = None")),
    ("Azure DevOps: a PR id from another project of the organisation, its repository named "
     "the same, is taken as this one's",
     edit("daw/scripts/forge.py",
          '    if project is not None and str(project).lower() != remote["project"].lower():',
          "    if False:")),
    ("Azure DevOps: boot: a pull request of the wrong shape is dropped and the count printed "
     "is not the count of open PRs",
     edit("daw/scripts/forge.py",
          '            return None, "az returned a pull request of a shape it should not."',
          "            continue")),
    ("the receipt's PR number reaches `gh pr view` unchecked, where a branch or a flag is "
     "read too",
     edit("daw/scripts/forge.py",
          "    if not (str(number).isascii() and str(number).isdigit()):\n"
          "        return NO_VERDICT\n    got = _asked(",
          "    got = _asked(")),
    ("the receipt's PR number reaches `gh pr view` as any Unicode digit, not ASCII only",
     edit("daw/scripts/forge.py",
          "    if not (str(number).isascii() and str(number).isdigit()):",
          "    if not str(number).isdigit():")),
    ("Azure DevOps: the receipt's PR number reaches `az repos pr show` as any Unicode digit",
     edit("daw/scripts/forge.py",
          '    if not (number.isascii() and number.isdigit()) or not _az_safe(remote["org"]):',
          '    if not number.isdigit() or not _az_safe(remote["org"]):')),
    ("Azure DevOps: a percent-encoded project name reaches az still encoded",
     edit("daw/scripts/forge.py",
          "    org, project, repo = unquote(org), unquote(project), _strip_git(unquote(repo))",
          "    org, project, repo = unquote(org), project, _strip_git(unquote(repo))")),
    ("Azure DevOps: a DefaultCollection visualstudio.com URL is no longer read",
     edit("daw/scripts/forge.py", "            parts = parts[1:]           # the collection",
          "            pass                        # the collection")),
    ("Azure DevOps: the `forge:` override no longer wins over the remote",
     edit("daw/scripts/forge.py", "    if not chosen:\n        chosen = remote",
          "    if True:\n        chosen = remote")),
    ("Azure DevOps: an invalid .daw/config.yml reads as no override, and the forge is asked "
     "anyway",
     edit("daw/scripts/forge.py",
          '    except daw_config.Invalid:\n'
          '        return _say(why, UNKNOWN_FORGE)\n',
          '    except daw_config.Invalid:\n'
          '        return None\n')),
    ("Azure DevOps: a GitHub remote is sent to az, which changes GitHub's behaviour",
     edit("daw/scripts/forge.py",
          '        chosen = remote["provider"] if remote else "github"',
          '        chosen = "azure"')),
    ("Azure DevOps: `active` no longer maps to OPEN, so an open PR is no verdict",
     edit("daw/scripts/forge.py", '    if status == "active":\n        return "OPEN"',
          '    if status == "active":\n        return None')),
    ("Azure DevOps: `completed` with a succeeded merge no longer maps to MERGED",
     edit("daw/scripts/forge.py", '        return "MERGED"\n', '        return None\n')),
    ("Azure DevOps: `abandoned` no longer maps to CLOSED, so the gate stops refusing it",
     edit("daw/scripts/forge.py", '    if status == "abandoned":\n        return "CLOSED"',
          '    if status == "abandoned":\n        return None')),
    ("Azure DevOps: an unknown state (a merge that did not succeed) passes for merged",
     edit("daw/scripts/forge.py",
          '    if status == "completed" and str(pr.get("mergeStatus") or "").lower() == "succeeded":',
          '    if status == "completed":')),
    ("Azure DevOps: `refs/heads/` stays on the source branch",
     edit("daw/scripts/forge.py",
          '    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref',
          "    return ref")),
    ("Azure DevOps: gate: az exits non-zero and its output is still read as the answer",
     edit("daw/scripts/forge.py",
          '    if not got.asked:\n'
          '        return _say(why, got.failure)\n'
          '    try:\n',
          '    if not got.asked:\n'
          '        return []\n'
          '    try:\n')),
    ("Azure DevOps: az cannot run (missing, timed out) and the error escapes as an exception",
     edit("daw/scripts/forge.py",
          '    if not got.asked:\n'
          '        return _say(why, got.failure)\n'
          '    try:\n',
          '    try:\n')),
    ("Azure DevOps: az answers the wrong shape and what parses is kept as the answer",
     edit("daw/scripts/forge.py",
          '    out = [_az_pr(p) for p in prs] if isinstance(prs, list) else [None]\n',
          '    out = [p for p in map(_az_pr, prs if isinstance(prs, list) else []) if p]\n')),
    ("Azure DevOps: a value starting with `-` reaches az, where it reads as a flag",
     edit("daw/scripts/forge.py",
          '    return all(isinstance(v, str) and v and not v.startswith("-") for v in values)',
          "    return True")),
    ("Azure DevOps: a PR id from another repository of the organisation is taken as this one's",
     edit("daw/scripts/forge.py",
          '    if name is not None and str(name).lower() != remote["repo"].lower():',
          "    if False:")),
    ("Azure DevOps: boot: az exits non-zero and the boot prints nothing, as if no PR were open",
     edit("daw/scripts/forge.py",
          '        return None, "az: %s" % got.failure\n',
          '        return "[]", None\n')),
    ("Azure DevOps: boot: votes asking for changes are no longer called out",
     edit("daw/scripts/forge.py", '    if any(r["vote"] <= -5 for r in votes):',
          '    if False:')),
    # ── The family's reads on Azure DevOps (#90) ──
    ("Azure DevOps: the default branch `az repos show` names is replaced by a guessed main",
     edit("daw/scripts/forge.py",
          '        branch = _az_head(json.loads(out).get("defaultBranch")) if err is None else None',
          '        branch = "main" if err is None else None')),
    ("Azure DevOps: `az repos list` without --detect false, so az infers an organisation "
     "from the cwd",
     edit("daw/scripts/forge.py",
          '                         "--detect", "false", "-o", "json"], cwd, LIST_TIMEOUT)',
          '                         "-o", "json"], cwd, LIST_TIMEOUT)')),
    ("Azure DevOps: a `repos list` entry with no name is skipped, so the sweep reads a "
     "smaller project in green",
     edit("daw/scripts/forge.py",
          '            return _say(why, "az listed a repository of %s/%s with no name" % (org, project))',
          "            continue")),
    ("Azure DevOps: the zip export at the branch, not the commit the head named",
     edit("daw/scripts/forge.py",
          '                         "versionDescriptor.version=%s" % sha,\n'
          '                         "versionDescriptor.versionType=commit",\n'
          '                         "$format=zip"',
          '                         "versionDescriptor.version=main",\n'
          '                         "versionDescriptor.versionType=branch",\n'
          '                         "$format=zip"')),
    ("Azure DevOps: a zip member that escapes the scratch directory is unpacked",
     edit("daw/scripts/forge.py",
          "            if not _inside(root, info.filename):\n"
          "                return _say(why, ESCAPE)\n",
          "")),
    ("Azure DevOps: a zip link is unpacked as a file",
     edit("daw/scripts/forge.py",
          "            if _zip_link(info):\n                continue\n", "")),
    ("Azure DevOps: the zip's declared-size cap is gone, so a bomb is unpacked",
     edit("daw/scripts/forge.py",
          "        if sum(i.file_size for i in infos) > MAX_TREE_BYTES:",
          "        if False:")),
    ("Azure DevOps: a file read the forge could not make is an empty file again",
     edit("daw/scripts/family_impact.py",
          "        if got is forge.NO_VERDICT or got is forge.NO_COMMIT:\n"
          "            return None,",
          "        if got is forge.NO_VERDICT or got is forge.NO_COMMIT:\n"
          "            files[path] = \"\"\n"
          "            continue\n"
          "            return None,")),
    ("Azure DevOps: the sweep's Azure listing goes back to gh",
     edit("daw/scripts/family_catalog.py",
          "        names = forge.repos_of(org, why=why)",
          "        names = sorted(n.strip() for n in (_gh(\"api\", \"orgs/%s/repos\" % org, "
          "\"--paginate\", \"--jq\", \".[].name\") or \"\").splitlines() if n.strip()) "
          "or forge.NO_VERDICT")),
    ("GitHub: a repository name that starts with `.` (`.github`) is refused again, so the sweep of any organisation that has one cannot list it",
     edit("daw/scripts/forge.py",
          '_GH_REPO = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]*$")',
          '_GH_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")')),
    ("GitHub: a listed or given repository named `.` or `..` is taken as a name",
     edit("daw/scripts/forge.py",
          '    return bool(_GH_REPO.match(name)) and name not in (".", "..")',
          '    return bool(_GH_REPO.match(name))')),
    ("Azure DevOps: a disabled repository is listed, and the sweep reports it as an outage",
     edit("daw/scripts/forge.py",
          '        if repo.get("isDisabled") is True:\n            continue\n', "")),
    ("GitHub: the tarball is held in memory before its size cap applies",
     edit("daw/scripts/forge.py",
          '(slug, sha), to=fh,\n'
          '                         timeout',
          '(slug, sha),\n'
          '                         timeout')),
    # ── The suite stops depending on the user's global git config (#124) ──
    #
    # Each test that reads its own bare remote back scopes
    # safe.bareRepository=all to that one git command. Without it, a machine
    # with safe.bareRepository=explicit set globally fails the test while the
    # script it measures is fine. tests/test_bare_remote_scoping.py runs the
    # four under that config, so dropping any one scoping goes red.
    ('the bootstrap test reads its bare remote through the global config again, and fails where safe.bareRepository=explicit is set',
     edit('tests/test_family_catalog.py',
          '["git", "-c", "safe.bareRepository=all", "-C", str(bare), "show",',
          '["git", "-C", str(bare), "show",')),
    ('the publish test reads its bare remote through the global config again, and fails where safe.bareRepository=explicit is set',
     edit('tests/test_family_index_pr.py',
          '["git", "-c", "safe.bareRepository=all", "-C", str(bare), "branch", "--list"]',
          '["git", "-C", str(bare), "branch", "--list"]')),
    ('the update-row test reads its bare remote through the global config again, and fails where safe.bareRepository=explicit is set',
     edit('tests/test_family_index_pr.py',
          '["git", "-c", "safe.bareRepository=all", "-C", str(bare), "show",',
          '["git", "-C", str(bare), "show",')),
    ('the install-push test reads its bare remote through the global config again, and fails where safe.bareRepository=explicit is set',
     edit('tests/test_validators.py',
          '["git", "-c", "safe.bareRepository=all", "-C", str(bare), "rev-parse", _rama(r)]',
          '["git", "-C", str(bare), "rev-parse", _rama(r)]')),
    # ── The organization's config from the workspace (#100): one fault for
    # each refusal, every one killed by tests/test_config_record.py,
    # test_forge.py, test_daw_workspace.py, test_validate_transition.py or
    # test_daw_init.py, with fake gh, az and git on PATH.
    ("any gh error reads as a workspace with no config file",
     edit("daw/scripts/forge.py",
          '    if not got.asked:\n'
          '        return None, str(got.failure)\n'
          '    return (got.out, None) if got.yes else (None, "absent")\n',
          '    if not got.asked:\n'
          '        return None, "absent"\n'
          '    return (got.out, None) if got.yes else (None, "absent")\n')),
    ("any az error reads as a workspace with no config file",
     edit("daw/scripts/forge.py",
          '        if ask.AZ_NO_ITEM.search(why):\n'
          '            # The item',
          '        if why:\n'
          '            # The item')),
    ("a path climbing out with `..` is asked of the forge",
     edit("daw/scripts/forge.py",
          '            and ".." not in path.split("/"))', "            and True)")),
    ("gh's answer is read as a file whatever its shape",
     edit("daw/scripts/forge.py",
          '    if not isinstance(data, dict) or data.get("type") != "file" \\\n'
          '            or data.get("encoding") != "base64" or not isinstance(data.get("content"), str):\n'
          "        return NO_VERDICT\n    return _decoded",
          "    return _decoded")),
    ("az's item is read whatever commit it names",
     edit("daw/scripts/forge.py",
          '            or not _SHA.match(str(data.get("commitId") or "")):\n',
          "            or False:\n")),
    ("two `## Repo family` sections read as the first",
     edit("daw/scripts/daw_workspace.py", "    if len(sections) > 1:\n", "    if False:\n")),
    ("two Workspace rows read as the first",
     edit("daw/scripts/daw_workspace.py", "    if len(rows) > 1:\n", "    if False:\n")),
    ("a Workspace row naming two slugs is not refused as two families",
     edit("daw/scripts/daw_workspace.py", "    if len(words) > 1:\n", "    if False:\n")),
    ("a Workspace field that is not a slug names a workspace",
     edit("daw/scripts/daw_workspace.py",
          "    if len(parts) not in (2, 3) or not all(", "    if False and not all(")),
    ("an uncommitted Workspace row chooses where the organization's rules come from",
     edit("daw/scripts/daw_workspace.py",
          '    if ask.head(root) is not None:\n'
          '        return ask.file_at(',
          '    if False:\n'
          '        return ask.file_at(')),
    ("the workspace reads itself as a member of its own family",
     edit("daw/scripts/daw_workspace.py",
          "    own = _own_slug(root)\n",
          "    return False\n    own = _own_slug(root)\n")),
    ("an untracked family map makes a member read as the workspace, dropping its rules",
     edit("daw/scripts/daw_workspace.py",
          '    if ask.head(root) is not None:\n'
          '        return bool(',
          '    if False:\n'
          '        return bool(')),
    ("an unreachable workspace reads as one with no config",
     edit("daw/scripts/daw_workspace.py",
          "    raise Unreachable(reason, _remedies(ws, sibling))\n",
          '    return {"text": None, "sha": None, "how": "unreachable"}\n')),
    ("a sibling clone that cannot be fetched is read stale",
     edit("daw/scripts/daw_workspace.py",
          '"fetch", "--quiet", "origin", act=True, timeout=60).must()\n',
          '"fetch", "--quiet", "origin", act=True, timeout=60)\n')),
    ("the family scripts hand an Azure DevOps workspace to gh",
     edit("daw/scripts/daw_workspace.py",
          '    if ws and ws.get("provider") == "azure":\n', "    if False:\n")),
    ("a repository file relaxing the organization's rule does not name both files",
     edit("daw/scripts/daw_config.py", "                if dotted in setter:\n",
          "                if False:\n")),
    ("a ticket name that climbs out of .daw-sessions/ names a recorded config",
     edit("daw/scripts/daw_config.py",
          "    if not isinstance(ticket, str) or not _TICKET.match(ticket):\n",
          "    if not isinstance(ticket, str):\n")),
    ("a recorded config whose texts were edited is read",
     edit("daw/scripts/daw_config.py",
          '            or digest(org[1], rep[1]) != expected["digest"] \\\n', "")),
    ("a recorded config whose effective was edited is read",
     edit("daw/scripts/daw_config.py",
          '    if _without_retired(rec.get("effective")) != _without(_jsonable(effective), added) \\\n'
          '            or _without_retired(rec.get("origin")) != {k: v for k, v in origin.items()\n'
          '                                                       if k not in added}:\n',
          "    if False:\n")),
    ("a ticket past CLASSIFY reads the live config instead of its record",
     edit("daw/scripts/daw_config.py", "    held = _ticket_config(repo)\n",
          "    held = None\n")),
    ("an unreachable workspace lets the ticket leave CLASSIFY",
     edit("daw/scripts/transition.py",
          "    except daw_workspace.Unreachable as why:\n        print(",
          "    except daw_workspace.Unreachable as why:\n        return None\n        print(")),
    ("a config that does not resolve lets the ticket leave CLASSIFY",
     edit("daw/scripts/transition.py",
          "    except daw_config.Invalid as why:\n        print(\"daw-transition: the config",
          "    except daw_config.Invalid as why:\n        return None\n        print(\"daw-transition: the config")),
    ("the edge out of CLASSIFY needs no recorded config",
     edit("daw/scripts/validate-transition.py",
          '    if new_state.get("config") is not None or not new_state.get("ticket"):\n        return None\n    return ("leaving CLASSIFY',
          '    return None\n    return ("leaving CLASSIFY')),
    ("the hook lets a Write leave CLASSIFY with no recorded config",
     edit("daw/scripts/validate-transition.py",
          "            reason = config_record_missing(root, old_state, new_state)\n",
          "            reason = None\n")),
    ("a recorded config the journal does not witness is honoured",
     edit("daw/scripts/validate-transition.py",
          '    if seen is not None and seen != cfg["digest"]:\n', "    if False:\n")),
    ("an edited recorded config is not refused as tampered by the gate",
     edit("daw/scripts/validate-transition.py",
          "        dc.verify_record(root, ticket, cfg)\n", "        pass\n")),
    ("`config` may change after the ticket left CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "            and cfg != old_cfg:\n        raise Block(\n            \"`config` changed",
          "            and False:\n        raise Block(\n            \"`config` changed")),
    ("`config` may appear mid-ticket",
     edit("daw/scripts/validate-transition.py",
          "            and not (leaving or resuming or old_phase == CLASSIFY):\n",
          "            and False:\n")),
    ("`config` may be anything but `{workspace_sha, digest}`",
     edit("daw/scripts/validate-transition.py",
          '    if cfg is not None and not (isinstance(cfg, dict) and isinstance(cfg.get("digest"), str)\n',
          '    if False and not (isinstance(cfg, dict) and isinstance(cfg.get("digest"), str)\n')),
    ("an idle state keeps the last ticket's recorded config",
     edit("daw/scripts/validate-transition.py",
          '    if new_state.get("config") is not None:\n        raise Block(\n            "at IDLE',
          '    if False:\n        raise Block(\n            "at IDLE')),
    ("/daw-init replaces an existing `## Repo family` section without --force",
     edit("daw/scripts/daw_init.py", "    if found and not force:\n", "    if False:\n")),
    ("/daw-init records a workspace that is not a slug",
     edit("daw/scripts/daw_init.py",
          "    except daw_workspace.Invalid as why:\n        raise Refused(str(why))\n",
          "    except daw_workspace.Invalid as why:\n"
          '        ws = {"provider": "github", "slug": slug}\n')),
    ("/daw-init prints any --owners value into the proposal",
     edit("daw/scripts/daw_init.py",
          "    if owners is not None and not _OWNER.match(owners):\n", "    if False:\n")),
    # #102: a ticket's state lives on its branch. One fault per refusal, each
    # killed by tests/test_state_*.py (C11).
    ("the agent may edit the ticket's state in daw/tickets/ with a write tool",
     edit("daw/scripts/validate-transition.py",
          "    if not _in_ticket_folder(rel):\n        return None\n    # Its receipts",
          "    if True:\n        return None\n    # Its receipts")),
    ("the agent may write daw/tickets/ through the shell",
     edit("daw/scripts/hook-gate.py",
          "    return bool(_TICKET_FOLDER_WRITE.search(command or \"\"))",
          "    return False")),
    ("the commit gate counts DAW's folder as the agent's change",
     edit("daw/scripts/validate-transition.py",
          "        if _in_ticket_folder(path):\n            continue                     # DAW's own folder",
          "        if False:\n            continue                     # DAW's own folder")),
    ("an altered copy of DAW's folder rides along with the agent's commit",
     edit("daw/scripts/hook-gate.py",
          "    altered = sorted(names(\"--cached\") & names())\n",
          "    altered = []\n")),
    ("a signature that needs a prompt no longer stops the transition",
     edit("daw/scripts/transition.py",
          '    if ask.git(root, "config", "--bool", "commit.gpgsign", no=(1,)).line != "true":\n',
          '    if True:\n')),
    ("DAW keeps committing to the branch after the pull request opens",
     edit("daw/scripts/transition.py",
          "    return not (held(old_state) or held(new_state))",
          "    return True")),
    ("a new ticket starts beside an open legacy ticket",
     edit("daw/scripts/transition.py",
          "            and daw_state.resolve(daw_state.root_of(args.state))[0] == \"legacy\"):",
          "            and False):")),
    ("a state.json that breaks the schema is read as sound",
     edit("daw/scripts/daw_state.py",
          "        if errors:\n            raise Corrupt(\"%s breaks daw/state.schema.json",
          "        if False:\n            raise Corrupt(\"%s breaks daw/state.schema.json")),
    ("the resolver matches a ticket's folder by substring of the branch",
     edit("daw/scripts/daw_state.py",
          '(n for n in names if daw_branch.ticket_names_branch(n, branch))',
          '(n for n in names if n in branch)')),
    ("a refused DAW commit leaves the rejected state staged",
     edit("daw/scripts/transition.py",
          '        daw_lease.undo_index(root, rel)\n',
          "")),
    ("a ticket closed past its pull request keeps the next ticket from leaving CLASSIFY",
     edit("daw/scripts/transition.py",
          "    settled = _settle_closed_folders(root)\n    if settled:\n        return settled\n", "")),
    ("a CLASSIFY started on a paused ticket's branch is shadowed by the paused ticket",
     edit("daw/scripts/daw_state.py",
          "        if not (paused and os.path.isfile(classify_path(root))):\n",
          "        if True:\n")),
    ("a deleted ticket file reads as IDLE and skips the erase check",
     edit("daw/scripts/daw_state.py",
          "        erased = erased_ticket(root)\n        if erased:\n",
          "        erased = None\n        if erased:\n")),
    ("DAW's commit takes the whole index, not only its folder",
     edit("daw/scripts/transition.py",
          'root, "commit", "--only", "-m", msg, "--", rel, act=True',
          'root, "commit", "-m", msg, act=True')),
    # #106: tickets are born in the registry. One fault per rule, each killed
    # by tests/test_daw_new.py, test_ticket_registry_gate.py or
    # test_ticket_record_hook.py (C10).
    ("daw new reuses the highest number instead of taking the next",
     edit("daw/scripts/daw_tickets.py",
          "    return \"%s-%03d\" % (prefix, (max(nums) if nums else 0) + 1)",
          "    return \"%s-%03d\" % (prefix, (max(nums) if nums else 1))")),
    ("daw new gives up on a push that lost a race instead of retrying",
     edit("daw/scripts/daw_tickets.py",
          "    if any(m in said for m in _MOVED):\n        return \"moved\"",
          "    if False:\n        return \"moved\"")),
    ("daw new retries a push the remote refused for good",
     edit("daw/scripts/daw_tickets.py",
          "        if last != \"moved\":\n            break",
          "        if False:\n            break")),
    ("daw new forces its push over another clone's record",
     edit("daw/scripts/daw_tickets.py",
          '    got = ask.git(root, "push", "--porcelain", remote,',
          '    got = ask.git(root, "push", "--force", "--porcelain", remote,')),
    ("daw new reads an unreachable origin as an empty registry",
     edit("daw/scripts/daw_tickets.py",
          '        return ask.git(root, "ls-remote", "--exit-code", remote, REF, no=(2,), timeout=TIMEOUT).yes\n',
          '        got = ask.git(root, "ls-remote", "--exit-code", remote, REF, no=(2,), timeout=TIMEOUT)\n'
          '        return got.asked and got.yes\n')),
    ("daw new opens the issue before it knows the record has somewhere to go",
     edit("daw/scripts/daw_tickets.py",
          "    tip = ensure(root, remote, ref)          # reachable, or Failed: before any issue opens\n",
          "    try:\n        tip = ensure(root, remote, ref)\n    except Failed:\n        tip = None\n")),
    ("a failure after the issue opened, other than a refused push, does not name the issue",
     edit("daw/scripts/daw_tickets.py",
          "        if opened is not None:\n"
          "            raise _opened_but(opened, str(why), tier, title) from None\n",
          "        if False:\n"
          "            raise _opened_but(opened, str(why), tier, title) from None\n")),
    ("daw new opens the issue before it knows git can sign the record as someone",
     multi(edit("daw/scripts/daw_tickets.py",
                "    author = _author(root)                   # a missing git identity fails before anything\n",
                "    author = None\n"),
           edit("daw/scripts/daw_tickets.py",
                "render(_record(root, ticket, tier, title, url, author, autonomy), path)",
                "render(_record(root, ticket, tier, title, url, author or _author(root), autonomy), path)"))),
    ("daw new --issue opens another issue instead of reading the one named",
     edit("daw/scripts/daw_tickets.py",
          "        if issue is not None:\n            got, why = forge.issue_view(home, str(issue))",
          "        if False:\n            got, why = forge.issue_view(home, str(issue))")),
    ("a family member opens its ticket's issue in its own repository, not the workspace's",
     edit("daw/scripts/daw_tickets.py",
          "        home = issue_home(root)              # a family's issues are the workspace's\n",
          "        home = root\n")),
    ("daw new writes a second record for an issue that has one",
     edit("daw/scripts/daw_tickets.py",
          "        if taken:\n            raise Failed(\"issue %s already has a record",
          "        if False:\n            raise Failed(\"issue %s already has a record")),
    ("daw new --issue under another tier writes a second ticket for the issue",
     edit("daw/scripts/daw_tickets.py",
          "        taken = issue_taken(names_at(root, tip), number)\n",
          "        taken = \"%s.md\" % ticket if \"%s.md\" % ticket in names_at(root, tip) else None\n")),
    ("a title with a `|` or a newline reaches the record",
     edit("daw/scripts/daw_tickets.py",
          "    if \"\\n\" in title or \"\\r\" in title or \"|\" in title:",
          "    if False:")),
    ("a record's table is read without its rules",
     edit("daw/scripts/daw_tickets.py",
          "    _check_parts(parts, rows_at, where)\n    header[\"parts\"] = parts",
          "    header[\"parts\"] = parts")),
    ("a record's header is read without its schema",
     edit("daw/scripts/daw_tickets.py",
          "    _check_header(header, where)\n    _check_id(header[\"id\"], header[\"tier\"], \"%s:1\" % where)",
          "    _check_id(header[\"id\"], header[\"tier\"], \"%s:1\" % where)")),
    ("one broken record blocks daw new for everyone",
     edit("daw/scripts/daw_tickets.py",
          "    load_all(root, tip, broken)\n",
          "    load_all(root, tip)\n")),
    ("daw new skips a broken record without naming it",
     edit("daw/scripts/daw_tickets.py",
          "    for bad in broken:\n        print(",
          "    for bad in []:\n        print(")),
    ("a record filed under another ID is read as that ID's",
     edit("daw/scripts/daw_tickets.py",
          "    if \"%s.md\" % rec[\"id\"] != os.path.basename(path):",
          "    if False:")),
    ("the gate lets an ID with no record leave CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "    if rec is None:\n        return (\"leaving CLASSIFY with %s: %s has no ticket record",
          "    if False:\n        return (\"leaving CLASSIFY with %s: %s has no ticket record")),
    ("the hook lets a Write leave CLASSIFY with an ID that has no record",
     edit("daw/scripts/validate-transition.py",
          "            reason = _check_ticket_registered(root, old_state, new_state, state_path)\n",
          "            reason = None\n")),
    ("transition.py judges the registry without fetching it",
     edit("daw/scripts/transition.py",
          '                    daw_tickets.fetch(_root, _remote, _ref)\n',
          '                    pass\n')),
    ("transition.py lets an ID with no record leave CLASSIFY",
     edit("daw/scripts/transition.py",
          "            if _reason:\n                print(\"daw-transition: %s%s\" % (",
          "            if False:\n                print(\"daw-transition: %s%s\" % (")),
    ("a Write of a ticket record is not sent to daw new",
     edit("daw/scripts/validate-transition.py",
          "    if _is_ticket_record(rel):\n        return (",
          "    if False:\n        return (")),
    ("the agent may write the registry branch through the shell",
     edit("daw/scripts/hook-gate.py",
          "    return bool(_REGISTRY_WRITE.search(command or \"\"))",
          "    return False")),
    ("a quoted ref slips past the hook's registry-write check",
     edit("daw/scripts/hook-gate.py",
          "_REGISTRY_REF = r\"[\\\"']?(?:\\+?",
          "_REGISTRY_REF = r\"(?:\\+?")),
    ("git's shorthand destination `remotes/origin/daw/tickets` slips past the hook",
     edit("daw/scripts/hook-gate.py",
          "    r\"fetch\\b[^|;&]*:[\\\"']?(?:(?:refs/)?(?:heads|remotes/[^\\s/]+)/)?daw/tickets",
          "    r\"fetch\\b[^|;&]*:[\\\"']?refs/(?:heads|remotes/[^\\s/]+)/daw/tickets")),
    ("/daw-init leaves a missing registry branch missing",
     edit("daw/scripts/daw_init.py",
          "        if not existed:\n            daw_tickets.ensure(repo, remote, ref)\n",
          "        if False:\n            daw_tickets.ensure(repo, remote, ref)\n")),
    # #103: a ticket's proof lives in its folder. One fault per check that
    # moved, each killed by tests/test_ticket_proof.py and the #102 tests (C9).
    ("a validator writes its receipt to .daw-sessions/ on a ticket's branch",
     edit("daw/scripts/daw_receipt.py",
          "        proof = ds.proof_ticket(root)\n", "        proof = None\n")),
    ("a ticket's receipt carries no moment",
     edit("daw/scripts/daw_receipt.py",
          "        if ticket:\n            fh.write(\"at: %s\\n\" % at)",
          "        if False:\n            fh.write(\"at: %s\\n\" % at)")),
    ("a gate reads a ticket's receipts from .daw-sessions/",
     edit("daw/scripts/validate-transition.py",
          "    return daw_state.receipts_dir(root, daw_state.proof_ticket_for(root, ticket))",
          "    return daw_state.receipts_dir(root, None)")),
    ("a ticket's receipts are witnessed by the root journal",
     edit("daw/scripts/validate-transition.py",
          "    return daw_state.ticket_journal_path(root, daw_state.proof_ticket_for(root, ticket))",
          "    return daw_state.journal_path(root)")),
    ("a ticket's journal removed whole reads as unknown, not removed",
     edit("daw/scripts/validate-transition.py",
          "        return set() if started else None\n    entries = _proof_journal_lines(",
          "        return None\n    entries = _proof_journal_lines(")),
    ("the spent records of a ticket are not read from its folder",
     edit("daw/scripts/validate-transition.py",
          "    entries = _proof_journal_lines(root, ticket)\n    if not entries:\n        return None\n",
          "    entries = _read_journal_file(daw_state.journal_path(root))\n"
          "    if not entries:\n        return None\n")),
    ("a ticket's transitions are journalled at the root, not in its folder",
     edit("daw/scripts/validate-transition.py",
          "    if kind == \"ticket\":\n        return daw_state.ticket_journal_path(root, ticket)\n",
          "    if False:\n        return daw_state.ticket_journal_path(root, ticket)\n")),
    ("the root journal keeps no mirror of a ticket's transitions",
     edit("daw/scripts/validate-transition.py",
          "        _mirror_transitions(state_path, history)\n", "")),
    ("history.md is not regenerated at a transition",
     edit("daw/scripts/validate-transition.py",
          "        _mirror_transitions(state_path, history)\n        write_history(state_path)\n",
          "        _mirror_transitions(state_path, history)\n")),
    ("a hand-edited history.md is not refused",
     edit("daw/scripts/validate-transition.py",
          "    reason = history_disagrees(state_path) or _journal_prefix_rewritten(state_path)",
          "    reason = _journal_prefix_rewritten(state_path)")),
    ("a ticket opened before #103 is refused for a history.md it never had",
     edit("daw/scripts/validate-transition.py",
          "    if not os.path.lexists(journal_path(state_path)) and not os.path.lexists(path):\n",
          "    if False:\n")),
    ("a missing history.md beside the ticket's journal is not refused",
     edit("daw/scripts/validate-transition.py",
          "    if not os.path.lexists(journal_path(state_path)) and not os.path.lexists(path):\n",
          "    if not os.path.lexists(journal_path(state_path)) or not os.path.lexists(path):\n")),
    ("a ticket opened before #103 loses the config it recorded in .daw-sessions/",
     edit("daw/scripts/daw_state.py",
          "        if (not os.path.lexists(folder) and os.path.lexists(legacy)\n",
          "        if (False\n")),
    ("a stale .daw-sessions config takes a new ticket's record from its folder",
     edit("daw/scripts/daw_state.py",
          "                and os.path.lexists(ticket_path(root, ticket))):\n",
          "                ):\n")),
    ("a ticket opened before #103 has its config's witness read from its folder",
     edit("daw/scripts/validate-transition.py",
          "        # `.daw-sessions/`, and its witness in the root journal.\n"
          "        journal = daw_state.journal_path(root)\n",
          "        # `.daw-sessions/`, and its witness in the root journal.\n"
          "        pass\n")),
    ("a rewritten prefix of a ticket's journal is not refused",
     edit("daw/scripts/validate-transition.py",
          '.startswith(committed.replace(b"\\r\\n", b"\\n")):\n'
          '        return None\n',
          '.startswith(b""):\n'
          '        return None\n')),
    ("the pre hook never asks the ticket's proof",
     edit("daw/scripts/validate-transition.py",
          "    _check_ticket_proof(state_path)\n    phase = disk.get(\"phase\", IDLE)\n",
          "    phase = disk.get(\"phase\", IDLE)\n")),
    ("the post hook never asks the ticket's proof",
     edit("daw/scripts/validate-transition.py",
          "    _check_ticket_proof(state_path)\n    # IDLE with no history",
          "    # IDLE with no history")),
    ("a write to a ticket's receipts, journal or history gets no reason of its own",
     edit("daw/scripts/daw_state.py",
          "    if not m:\n        return None\n    return (\"`%s` is the ticket's proof",
          "    if True:\n        return None\n    return (\"`%s` is the ticket's proof")),
    ("the shell guard gives no reason of its own for a ticket's proof",
     edit("daw/scripts/hook-gate.py",
          "            if _proof:\n                deny(args.dialect, \"DAW blocked this command: \" + _proof)\n",
          "")),
    ("a ticket's recorded config is written to .daw-sessions/",
     edit("daw/scripts/daw_state.py",
          "    if record_in_folder(root, ticket):\n        folder = os.path.join(ticket_dir(root, ticket), CONFIG)",
          "    if False:\n        folder = os.path.join(ticket_dir(root, ticket), CONFIG)")),
    ("the recorded config's witness goes to the root journal",
     edit("daw/scripts/daw_receipt.py",
          "        proof = ticket if ds.record_in_folder(root, ticket) else None\n",
          "        proof = None\n")),
    ("the recorded config's witness is read from the root journal",
     edit("daw/scripts/validate-transition.py",
          "    journal = daw_state.ticket_journal_path(root, ticket if in_folder else None)\n",
          "    journal = daw_state.ticket_journal_path(root, None)\n")),
    ("the evidence an edge accepted is not copied into the ticket's folder",
     edit("daw/scripts/transition.py",
          "    names = _evidence_for_edge(root, vt, old_state, new_state, late)\n", "    names = []\n")),
    ("a block review is copied under the whole N/M marker",
     edit("daw/scripts/transition.py",
          '            names.append("review-block-%s.md" % finished)\n',
          '            names.append("review-block-%s.md" % new_state.get("block"))\n')),
    ("a block review is copied only on a move that adds a history entry",
     edit("daw/scripts/transition.py",
          '    if old_state.get("phase") == new_state.get("phase"):\n',
          '    if fresh and old_state.get("phase") == new_state.get("phase"):\n')),
    ("the impact verdict is copied on every transition",
     edit("daw/scripts/transition.py",
          '    for entry in fresh:\n        if entry.get("from") == "CLASSIFY":\n',
          '    for entry in fresh:\n        names.append("impact-%s.md" % ticket)\n'
          '        if entry.get("from") == "CLASSIFY":\n')),
    ("a go-back proposal no gate reads is copied into the ticket's folder",
     edit("daw/scripts/transition.py",
          '    for entry in fresh:\n        if entry.get("from") == "CLASSIFY":\n',
          '    for entry in fresh:\n        names.append("goback-proposal.txt")\n'
          '        if entry.get("from") == "CLASSIFY":\n')),
    ("a gate reads evidence only from .daw-work/",
     edit("daw/scripts/validate-transition.py",
          "    if proof and not os.path.exists(draft):\n",
          "    if False:\n")),
    ("a refused edge out of CLASSIFY leaves its config in an unborn folder",
     edit("daw/scripts/transition.py",
          "        atexit.register(_drop_unborn_folder, _cfg_root, _cfg_ticket)\n",
          "        pass\n")),
    # ── #114: DAW runs the project's tests (tests/test_local_tests.py) ───────
    ("the pre hook no longer asks for the block's red receipt",
     edit("daw/scripts/validate-transition.py",
          "        reason = red_receipt_missing(target, root, disk)\n",
          "        reason = None\n")),
    ("daw test red writes a receipt for a test that does not exist",
     edit("daw/scripts/daw_tests.py",
          '               for t in missing_tests(root, part, how.get("paths") or [])]\n',
          "               for t in ()]\n")),
    ("daw test red accepts a test that already passes",
     edit("daw/scripts/daw_tests.py",
          '        (passing if got["exit_code"] == 0 else failing).append(tid)\n',
          '        failing.append(tid)\n')),
    ("a test identifier starting with `-` reaches the runner as an option",
     edit("daw/scripts/daw_tests.py",
          '        if t.startswith("-") or "\\0" in t:\n',
          '        if "\\0" in t:\n')),
    ("daw test green runs only the block's tests, never the whole suite",
     edit("daw/scripts/daw_tests.py",
          '"the whole suite", None, should_stop)',
          '"the whole suite", block["tests"], should_stop)')),
    ("a test receipt the journal does not witness is honoured",
     edit("daw/scripts/daw_tests.py",
          '    if not seen or seen[-1].get("sha256") != _sha(data):\n',
          '    if False:\n')),
    ("a test command that exits 127 is read as a failure, not a skip",
     edit("daw/scripts/daw_tests.py",
          "    if proc.returncode in NOT_STARTED:\n",
          "    if False:\n")),
    ("tests.local.required no longer turns a skipped run into a refusal at VERIFY",
     edit("daw/scripts/daw_tests.py",
          '    soft = "fail" if strict else "warn"\n',
          '    soft = "warn"\n')),
    ("tests.local.required no longer refuses a write after a skipped red run",
     edit("daw/scripts/validate-transition.py",
          "        if daw_tests.required(root):\n",
          "        if False:\n")),
    ("F-VER-07 no longer compares the production files with the green receipt",
     edit("daw/scripts/daw_tests.py",
          "        stale = [rel for rel in sorted(now)",
          "        stale = [] and [rel for rel in sorted(now)")),
    ("VERIFY no longer asks F-VER-07",
     edit("daw/scripts/validate_verify.py",
          "        for level, msg in daw_tests.verify_findings(_root, _tk, spec_text):\n",
          "        for level, msg in []:\n")),
    ("a bare-name Required test reaches a positional runner without its file",
     edit("daw/scripts/daw_tests.py",
          "    if not _positional(local):\n        return [_name_only(t) for t in ids]\n",
          "    if True:\n        return [_name_only(t) for t in ids]\n")),
    ("a pytest-only path::name reaches a runner that selects by name",
     edit("daw/scripts/daw_tests.py",
          "        return [_name_only(t) for t in ids]\n",
          "        return ids\n")),
    ("the npm proposal hands test names to jest as path patterns again",
     edit("daw/scripts/daw_init.py",
          'NPM = {"command": "npm test --", "select": "--testNamePattern={tests}",',
          'NPM = {"command": "npm test --", "select": "{tests}",')),
    ("daw test red takes a test that timed out for a failing one",
     edit("daw/scripts/daw_tests.py",
          '        if got.get("timeout"):\n',
          '        if False:\n')),
    ("the red-receipt rule fails open on any fault, not only an unreadable config",
     edit("daw/scripts/validate-transition.py",
          "    except daw_tests.daw_config.Invalid:\n",
          "    except Exception:\n")),
    # ── #155: coverage measured from the report (tests/test_coverage_measured.py) ──
    ("F-VER-08 lets the change's lines under the floor pass",
     edit("daw/scripts/daw_coverage.py",
          "        if pct < floor:\n",
          "        if False:\n")),
    ("F-VER-08 lets the total go down against the merge base",
     edit("daw/scripts/daw_coverage.py",
          'total is not None and total < base["line"]:',
          'total is not None and total < -1:')),
    ("a coverage receipt whose measured files changed since is honoured",
     edit("daw/scripts/daw_coverage.py",
          "    if changed:\n        return cov, None, (",
          "    if False:\n        return cov, None, (")),
    ("a report that cannot be read is recorded as measured, at 0%",
     edit("daw/scripts/daw_coverage.py",
          '        body.update(result="not-measured", reason=str(why))\n',
          '        body.update(result="measured", reason=str(why), totals={"line": 0.0}, '
          'change={"coverable": 0}, files={}, base={})\n')),
    ("a Cobertura report is said to carry a function figure",
     edit("daw/scripts/daw_coverage.py",
          'CARRIES = {"lcov": METRICS, "cobertura": ("line", "branch")}',
          'CARRIES = {"lcov": METRICS, "cobertura": METRICS}')),
    ("F-VER-03 asks for a measured figure the format does not carry",
     edit("daw/scripts/validate_verify.py",
          '        unmeasured = [k for k in ("line", "branch", "function") if measured[k] is None]\n',
          "        unmeasured = []\n")),
    ("F-TEST-04 asks for a measured figure the format does not carry",
     edit("daw/scripts/validate_tests.py",
          '        unmeasured = [n for n in ("line", "branch", "function") if measured[n] is None]\n',
          "        unmeasured = []\n")),
    ("a change with no coverable line is judged as 0%",
     edit("daw/scripts/daw_coverage.py",
          '    if change.get("coverable"):\n',
          "    if True:\n")),
    ("with no tests.coverage the verdict no longer says coverage was not measured",
     edit("daw/scripts/daw_coverage.py",
          '        return [("warn", "`tests.coverage` is not set: coverage',
          '        return [] and [("warn", "`tests.coverage` is not set: coverage')),
    ("VERIFY no longer asks F-VER-08",
     edit("daw/scripts/validate_verify.py",
          "        for level, msg in daw_coverage.verify_findings(_root, _tk):\n",
          "        for level, msg in []:\n")),
    ("a coverage report older than the green run is read as its own",
     edit("daw/scripts/daw_coverage.py",
          "    if mtime + MTIME_SLACK_S < started:\n",
          "    if False:\n")),
    ("a coverage report reached through a symlink is read",
     edit("daw/scripts/daw_coverage.py",
          "        if os.path.islink(walk):\n",
          "        if False:\n")),
    ("a Cobertura report with a DOCTYPE or an ENTITY is parsed",
     edit("daw/scripts/daw_coverage.py",
          '    if b"<!doctype" in lowered or b"<!entity" in lowered:\n',
          "    if False:\n")),
    ("a change may lower its own coverage floor against the merge base",
     edit("daw/scripts/daw_coverage.py",
          "    if before is not None and floor < before:\n",
          "    if False:\n")),
    ("F-VER-03 judges the model's numbers over the measured ones",
     edit("daw/scripts/validate_verify.py",
          "    if measured:\n        cov = {k: measured[k]",
          "    if False:\n        cov = {k: measured[k]")),
    ("F-TEST-04 judges the model's numbers over the measured ones",
     edit("daw/scripts/validate_tests.py",
          "    if measured:\n        line, branch, func",
          "    if False:\n        line, branch, func")),
    ("the merge base is measured again on every green run",
     edit("daw/scripts/daw_coverage.py",
          '    if cached and cached.get("sha") == base',
          '    if False and cached and cached.get("sha") == base')),
    ("the change's lines are not read from the diff",
     edit("daw/scripts/daw_coverage.py",
          "            lines.setdefault(cur, set()).update(range(start, start + count))\n",
          "            pass\n")),
    ("daw test green no longer reads the coverage report",
     edit("daw/scripts/daw_tests.py",
          "    if cov is not None:\n        # #155",
          "    if False:\n        # #155")),
    ("/daw-init proposes pytest-cov's report without the flags that write it",
     edit("daw/scripts/daw_init.py",
          'PYTEST_COV = " --cov --cov-branch --cov-report=xml:coverage.xml"',
          'PYTEST_COV = ""')),
    # #104: who works a ticket, across machines. One fault per rule, each
    # killed by tests/test_ticket_push.py and tests/test_ticket_lease.py (C9).
    ("the push of the ticket branch is forced",
     edit("daw/scripts/daw_lease.py",
          '    return ["push", REMOTE, "HEAD:refs/heads/" + branch]',
          '    return ["push", "--force", REMOTE, "HEAD:refs/heads/" + branch]')),
    ("a failed push is taken as landed without re-reading origin",
     edit("daw/scripts/daw_lease.py",
          "    if tip == local:\n        return None",
          "    if True:\n        return None")),
    ("a rejected push leaves its local commit behind",
     edit("daw/scripts/transition.py",
          '    daw_lease._undo(root, ticket, before, after)\n'
          '    return "the push',
          '    return "the push')),
    ("the lease ignores the clock tolerance",
     edit("daw/scripts/daw_lease.py",
          "    return since + (lease_minutes + tolerance_minutes) * 60\n",
          "    return since + lease_minutes * 60\n")),
    ("a reused process id is not told apart by its start time",
     edit("daw/scripts/daw_lease.py",
          '    if str(started) != str(owner.get("pid_started")):\n',
          "    if False:\n")),
    ("a live owner's ticket is taken with --orphan",
     edit("daw/scripts/daw_lease.py",
          "        if reason is None:\n            raise Refused(refusal(ticket, owner, hb_time, now))\n",
          "")),
    ("a take over commits no checkpoint of the leftovers",
     edit("daw/scripts/daw_lease.py",
          '        checkpoint(wt, ticket, previous[0].get("session") or "an unknown session")\n',
          "        pass\n")),
    ("a take over records no attempt",
     edit("daw/scripts/daw_lease.py",
          "        if previous:\n            saved.append(_journal(",
          "        if False:\n            saved.append(_journal(")),
    ("the release leaves the heartbeat ref on origin",
     edit("daw/scripts/daw_lease.py",
          '    gone = ask.git(root, "push", REMOTE, ":" + ref, act=True, timeout=NETWORK_TIMEOUT)\n',
          '    gone = ask.git(root, "remote", act=True)\n')),
    ("the hooks let a session that is not the owner move the ticket",
     edit("daw/scripts/hook-gate.py",
          "            if _owner:\n                deny(args.dialect, \"DAW blocked this command: \" + _owner)\n",
          "")),
    ("the hooks take a flag's value for the ticket a release names",
     edit("daw/scripts/validate-transition.py",
          "            elif flag:\n                pending = flag\n",
          "            elif flag:\n                pass\n")),
    ("the hooks judge only the first command of a compound line",
     edit("daw/scripts/validate-transition.py",
          "    for part in _COMMAND_PARTS.split(command):\n",
          "    for part in [command]:\n")),
    ("a quoted separator before --write hides a transition write from the hooks",
     edit("daw/scripts/validate-transition.py",
          "    return _owner_refusal_one(repo, command, session_id, now, writes_only=True)\n",
          "    return None\n")),
    ("an unread heartbeat is taken as none, and a live owner as orphaned",
     edit("daw/scripts/daw_lease.py",
          '            if not local_death(owner, proc, host):\n'
          '                raise Refused("origin\'s heartbeat',
          '            if False:\n'
          '                raise Refused("origin\'s heartbeat')),
    ("a failed fetch of the heartbeat reads the stale ref an earlier one left",
     edit("daw/scripts/daw_lease.py",
          '"+%s:%s" % (ref, ref), act=True,\n'
          '            timeout=NETWORK_TIMEOUT).must()\n',
          '"+%s:%s" % (ref, ref), act=True,\n'
          '            timeout=NETWORK_TIMEOUT)\n')),
    ("the hooks read the owner only from a local ticket branch",
     edit("daw/scripts/daw_lease.py",
          '    if branch:\n        return "refs/heads/" + branch\n    prefix = ',
          '    if branch or True:\n        return branch and "refs/heads/" + branch\n    prefix = ')),
    ("the hooks let a release name another session",
     edit("daw/scripts/validate-transition.py",
          "        if named is not None and daw_lease.safe_session(named) != session:\n",
          "        if verb == \"take\" and named is not None \\\n"
          "                and daw_lease.safe_session(named) != session:\n")),
    ("a release that names no session is not refused",
     edit("daw/scripts/daw_lease.py",
          '    if not session_ok(session):\n        raise Refused("--session takes this session\'s id',
          '    if False:\n        raise Refused("--session takes this session\'s id')),
    # #167: transition.py checks the ticket's owner itself, with the session the
    # command names. Each is killed by tests/test_owner_write.py.
    ("transition.py does not check the owner before a write",
     edit("daw/scripts/transition.py",
          '    if args.write and _kind == "ticket":\n        _owned = daw_lease.write_refusal(',
          '    if False:\n        _owned = daw_lease.write_refusal(')),
    ("a write that names no session passes on an owned ticket",
     edit("daw/scripts/daw_lease.py",
          "    if session is None or not session_ok(session):\n        return (",
          "    if session is None:\n        return None\n    if not session_ok(session):\n"
          "        return (")),
    ("the owner of a write is read from HEAD instead of origin's branch",
     edit("daw/scripts/daw_lease.py",
          '    tip = fetch_branch(root, branch) if branch and has_origin(root) else ""\n',
          '    tip = ""\n')),
    ("a write reads the owner off a stale ref when the fetch of origin's tip fails",
     edit("daw/scripts/daw_lease.py",
          '    tip = fetch_branch(root, branch) if branch and has_origin(root) else ""\n',
          '    try:\n'
          '        tip = fetch_branch(root, branch) if branch and has_origin(root) else ""\n'
          '    except ask.CouldNotAsk:\n'
          '        tip = "refs/remotes/%s/%s" % (REMOTE, branch)\n')),
    ("a refused resume leaves the ticket's branch checked out",
     edit("daw/scripts/transition.py",
          '        if end.code == 2:                # refused, so nothing of it stays\n',
          '        if False:                        # refused, so nothing of it stays\n')),
    ("a write names another session's id and passes",
     edit("daw/scripts/daw_lease.py",
          '    if owner.get("session") != session:\n'
          '        beat, note',
          '    if False:\n'
          '        beat, note')),
    ("the hooks let transition.py name another session",
     edit("daw/scripts/validate-transition.py",
          '        named = _lease_args(command.split())[1].get("--session")\n',
          "        named = None\n")),
    ("a clock tolerance of 0 falls back to the default",
     edit("daw/scripts/daw_lease.py",
          '"clock-tolerance-minutes": 0}',
          '"clock-tolerance-minutes": 1}')),
    # #105: `daw verify`, the pull request check. One fault per check (V0-V5),
    # per thing `--check` must not write, and per piece it leans on; each is
    # killed by tests/test_daw_verify.py, test_validators.py or test_ci_templates.py.
    ("verify lets a branch that names no ticket pass",
     edit("daw/scripts/daw_verify.py",
          '        run.add("V0-no-ticket", PASS if allowed is True else FAIL, subject,',
          '        run.add("V0-no-ticket", PASS, subject,')),
    ("verify passes a receipt that is not the one its validator computes",
     edit("daw/scripts/daw_verify.py",
          '    if differs:\n        run.add("V1-receipt", FAIL,',
          '    if False:\n        run.add("V1-receipt", FAIL,')),
    ("verify does not read a validator's failure on the committed artifact as a failure",
     edit("daw/scripts/daw_verify.py", "    if out.returncode == 2:\n", "    if False:\n")),
    ("verify re-runs SAST without the day it is asked on",
     edit("daw/scripts/daw_verify.py",
          '        argv += ["--today", today.isoformat()]\n', "        pass\n")),
    ("verify passes a gate the state claims with no receipt",
     edit("daw/scripts/daw_verify.py",
          '            if reason:\n                run.add("V2-gate", FAIL, gate,',
          '            if False:\n                run.add("V2-gate", FAIL, gate,')),
    ("verify passes a receipt no validator is recorded as writing",
     edit("daw/scripts/daw_verify.py",
          "        why = vt._receipt_unwitnessed(root, name, ticket)\n",
          "        why = None\n")),
    ("verify refuses a SAST receipt for the day it was earned",
     edit("daw/scripts/daw_verify.py",
          "    vt.ASOF_RECHECKED = True        # V1 re-ran SAST against the day asked on\n",
          "    vt.ASOF_RECHECKED = False\n")),
    ("verify passes a journal that is not the state's history",
     edit("daw/scripts/daw_verify.py",
          "        if mine is not None and rec is not None and vt._same_entry(mine, rec):\n",
          "        if True:\n")),
    ("verify passes a run that does not replay",
     edit("daw/scripts/daw_verify.py",
          "        vt.replay_run(state_path, graph, state)\n",
          "        pass\n")),
    ("verify passes a history.md that is not the journal's",
     edit("daw/scripts/daw_verify.py",
          "    differs = vt.history_disagrees(state_path)\n", "    differs = None\n")),
    ("verify passes an edited recorded config",
     edit("daw/scripts/daw_verify.py",
          '        effective = daw_config.verify_record(root, ticket, state.get("config"))\n',
          "        effective = None\n")),
    ("verify asks the forge with a recorded workspace that is not {slug, sha}",
     edit("daw/scripts/daw_verify.py",
          '    if not isinstance(ws, dict) or not isinstance(ws.get("slug"), str) \\\n'
          '            or not isinstance(ws.get("sha"), str):\n',
          "    if False:\n")),
    ("verify passes a workspace commit the forge does not have",
     edit("daw/scripts/daw_verify.py",
          '        run.add("V4-config", FAIL, "%s@%s" % (slug, sha),\n'
          '                "the forge says the workspace has no commit',
          '        run.add("V4-config", PASS, "%s@%s" % (slug, sha),\n'
          '                "the forge says the workspace has no commit')),
    ("verify passes when the forge cannot be asked",
     edit("daw/scripts/daw_verify.py",
          '        run.add("V4-config", NO_VERDICT, "%s@%s" % (slug, sha),',
          '        run.add("V4-config", PASS, "%s@%s" % (slug, sha),')),
    ("a workspace repo the token cannot read reads as no such commit",
     edit("daw/scripts/forge.py",
          '    raw, why = _gh_api(["repos/%s" % slug], cwd)\n    if raw is None:\n        return NO_VERDICT\n'
          '    raw, why = _gh_api(["repos/%s/commits/%s" % (slug, sha)',
          '    raw, why = _gh_api(["repos/%s/commits/%s" % (slug, sha)')),
    ("gh's no-such-commit reads as no verdict",
     edit("daw/scripts/forge.py",
          '    if why == "absent":\n'
          '        return NO_COMMIT\n',
          '    if why == "absent":\n'
          '        return NO_VERDICT\n')),
    ("verify lets a legacy ticket pass where the config forbids it",
     edit("daw/scripts/daw_verify.py",
          '        run.add("V5-legacy", PASS if allowed is True else FAIL, daw_state.LEGACY_STATE,',
          '        run.add("V5-legacy", PASS, daw_state.LEGACY_STATE,')),
    ("a validator under --check still writes its receipt and journal line",
     edit("daw/scripts/daw_receipt.py",
          "    name = compute(*args, **kwargs)[0] if CHECK else write(*args, **kwargs)\n",
          "    name = write(*args, **kwargs)\n")),
    ("a validator under --check still writes its report",
     edit("daw/scripts/validate_spec.py",
          "    if not args.check:\n        try:\n            report_path",
          "    if True:\n        try:\n            report_path")),
    ("a detached checkout ignores the branch verify names",
     edit("daw/scripts/daw_state.py",
          '    return named if _BRANCH_NAME.match(named) and ".." not in named else None\n',
          "    return None\n")),
    ("the GitHub template checks the pull request out without its history",
     edit("daw/ci/github-actions.yml", "          fetch-depth: 0\n",
          "          fetch-depth: 1\n")),
    ("the Azure template hands the pipeline a secret beyond its own token",
     edit("daw/ci/azure-pipelines.yml", "      AZURE_DEVOPS_EXT_PAT: $(System.AccessToken)\n",
          "      AZURE_DEVOPS_EXT_PAT: $(ADO_PAT)\n")),
    # #111: the worker's own identity. Each rule of daw/scripts/daw_worker.py,
    # and each writer's call to its redaction, killed by
    # tests/test_worker_identity.py (C7).
    ("a worker's commit carries the person as its author",
     edit("daw/scripts/daw_worker.py",
          '    env["GIT_AUTHOR_NAME"] = name\n    env["GIT_AUTHOR_EMAIL"] = email\n', "")),
    ("a worker's commit carries the person as its committer",
     edit("daw/scripts/daw_worker.py",
          '    env["GIT_COMMITTER_NAME"] = name\n    env["GIT_COMMITTER_EMAIL"] = email\n', "")),
    ("the approving person is not journalled in `by`",
     edit("daw/scripts/daw_worker.py", '{"record": "approval", "by": by,',
          '{"record": "approval", "by": None,')),
    ("a worker starts without worker.identity",
     edit("daw/scripts/daw_worker.py",
          '    if found is None:\n        return False, "the worker cannot start: %s" % why\n',
          "")),
    ("forge_env does not hand DAW_GITHUB_TOKEN to the forge CLI",
     edit("daw/scripts/daw_worker.py", "        if value:\n            env[cli_var] = value\n",
          "")),
    ("forge_env keeps the tokens the person's shell would pass on",
     edit("daw/scripts/daw_worker.py",
          "        for inherited in INHERITED[daw_var]:\n            env.pop(inherited, None)\n",
          "")),
    ("a forge question drops the env it was handed",
     edit("daw/scripts/forge.py",
          '    with _using(env):\n'
          '        target = _target(root, why)\n'
          '        if target is None:\n'
          '            return NO_VERDICT\n'
          '        provider, remote = target\n'
          '        if provider == "azure":\n'
          '            return _az_list(',
          '    with _using(None):\n'
          '        target = _target(root, why)\n'
          '        if target is None:\n'
          '            return NO_VERDICT\n'
          '        provider, remote = target\n'
          '        if provider == "azure":\n'
          '            return _az_list(')),
    ("gh runs outside the worker's environment",
     edit("daw/scripts/forge.py",
          'env=_ENV.get(), known=known)',
          'env=_ENV.get() if argv[0] == "az" else None, known=known)')),
    ("the boot's gh runs outside the worker's environment",
     edit("daw/scripts/forge.py",
          '    with _using(env):\n'
          '        target = _target(root, why)\n'
          '        if target is None:\n'
          '            return None, why[0]\n'
          '        provider, remote = target\n'
          '        if provider == "azure":\n'
          '            return _az_mine(',
          '    with _using(None):\n'
          '        target = _target(root, why)\n'
          '        if target is None:\n'
          '            return None, why[0]\n'
          '        provider, remote = target\n'
          '        if provider == "azure":\n'
          '            return _az_mine(')),
    ("az runs outside the worker's environment",
     edit("daw/scripts/forge.py",
          'env=_ENV.get(), known=known)',
          'env=_ENV.get() if argv[0] == "gh" else None, known=known)')),
    ("redact leaves the credential in the text",
     edit("daw/scripts/daw_worker.py",
          "                text = text.replace(form, REDACTED % var)\n", "")),
    ("redact does not say it replaced anything",
     edit("daw/scripts/daw_worker.py",
          "                text = text.replace(form, REDACTED % var)\n                replaced = True\n",
          "                text = text.replace(form, REDACTED % var)\n")),
    ("a journal line is written unredacted",
     edit("daw/scripts/daw_worker.py", "    return scrub(json.dumps(record, sort_keys=True))\n",
          "    return json.dumps(record, sort_keys=True)\n")),
    ("the gate's journal append skips redaction",
     edit("daw/scripts/validate-transition.py",
          "            for line in lines:\n                fh.write(daw_worker.journal_line(_stamp(line)) + \"\\n\")\n"
          "    except (OSError, TypeError, ValueError):\n        pass\n\n\ndef record_journal(",
          "            for line in lines:\n                fh.write(json.dumps(_stamp(line), sort_keys=True) + \"\\n\")\n"
          "    except (OSError, TypeError, ValueError):\n        pass\n\n\ndef record_journal(")),
    ("the journal's copy of the history skips redaction",
     edit("daw/scripts/validate-transition.py",
          "            for line in lines:\n                fh.write(daw_worker.journal_line(_stamp(line)) + \"\\n\")\n"
          "    except (OSError, TypeError, ValueError):\n        pass\n    if daw_state.kind_of",
          "            for line in lines:\n                fh.write(json.dumps(_stamp(line), sort_keys=True) + \"\\n\")\n"
          "    except (OSError, TypeError, ValueError):\n        pass\n    if daw_state.kind_of")),
    ("a receipt's journal line skips redaction",
     edit("daw/scripts/daw_receipt.py", "    return daw_worker.journal_line(record)\n",
          "    return json.dumps(record, sort_keys=True)\n")),
    ("a lease's journal line skips redaction",
     edit("daw/scripts/daw_lease.py", "        fh.write(daw_worker.journal_line(record) + \"\\n\")\n",
          "        fh.write(json.dumps(record, sort_keys=True) + \"\\n\")\n")),
    ("the state a transition writes skips redaction",
     edit("daw/scripts/transition.py",
          "    emitted = daw_worker.scrub(json.dumps(state, indent=2, ensure_ascii=False))\n",
          "    emitted = json.dumps(state, indent=2, ensure_ascii=False)\n")),
    ("the evidence copied into the ticket's folder skips redaction",
     edit("daw/scripts/transition.py", "                data = daw_worker.redact_bytes(fh.read())[0]\n",
          "                data = fh.read()\n")),
    ("daw report prints the credential",
     edit("daw/scripts/daw.py",
          "    print(daw_worker.scrub(json.dumps(rep, indent=2) if as_json else render(rep)))\n",
          "    print(json.dumps(rep, indent=2) if as_json else render(rep))\n")),
    ("the receipt dedupe compares the unredacted record with the redacted last line",
     edit("daw/scripts/daw_receipt.py",
          "            if without_at(last) != without_at(json.loads(line)):",
          "            if without_at(last) != without_at(record):")),
    ("a run with full access starts without DAW_ISOLATED=1",
     edit("daw/scripts/daw_worker.py", '    if env.get(ISOLATED) == "1":\n', "    if True:\n")),
    ("the baseline keeps a ✗ without the lines that say which test failed",
     edit("scripts/mutate.py", "        report.append(ln[depth:].rstrip())\n",
          "        pass\n", last=True)),
    ("the fast layer's ✗ no longer prints pytest's FAILED lines before its tail",
     edit("scripts/verify_install.sh",
          "    printf '%s\\n' \"$PYTEST_OUT\" | grep -E '^(FAILED|ERROR) ' | sed 's/^/      /'\n",
          "")),
    ("the boot's local `git remote` spends the forge's network budget again",
     edit("daw/scripts/session-boot.py",
          '    remote = ask.git(repo, "remote", timeout=GIT_TIMEOUT)\n',
          '    remote = ask.git(repo, "remote", timeout=timeout)\n')),
    ("the fast layer's flake check exits green with a test that failed one run in N",
     edit("scripts/mutate.py", "'daw-flake-fast-<n>.log')}\")\n    return 1\n",
          "'daw-flake-fast-<n>.log')}\")\n    return 0\n", last=True)),
    # Still 50 runs, in three rounds that do not fit the shard's 75 minutes (#214).
    ("the fast layer's 50 runs in CI go back to 5 in each of 10 jobs",
     multi(
         edit(".github/workflows/mutations.yml",
              "        job: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25]\n",
              "        job: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]\n"),
         edit(".github/workflows/mutations.yml", "--flake-check 2 --fast-layer\n", "--flake-check 5 --fast-layer\n"))),
    # #108: `daw list` only reads. One fault per rule, each killed by
    # tests/test_daw_list.py (C6); the lease's tolerance is #104's fault above.
    ("daw list matches a ticket's branch by a substring of its ID",
     edit("daw/scripts/daw_lease.py",
          '    return [n for n in names if "/" in n and daw_branch.ticket_names_branch(ticket, n)]\n',
          '    return [n for n in names if "/" in n and ticket in n]\n')),
    ("daw list takes a heartbeat it cannot read as orphaned",
     edit("daw/scripts/daw_list.py",
          '    except ask.CouldNotAsk as why:\n'
          '        row["unknown"] = (',
          '    except ask.CouldNotAsk as why:\n'
          '        row["orphaned"] = True\n'
          '        return\n'
          '        row["unknown"] = (')),
    ("daw list drops a part whose repository is missing",
     edit("daw/scripts/daw_list.py",
          "            listed.append(_part(repos, ticket, rec, part))\n",
          "            row = _part(repos, ticket, rec, part)\n"
          "            if repos.heads(part.get(\"repo\"))[0] is not None:\n"
          "                listed.append(row)\n")),
    ("daw list picks the first of several branches naming a ticket",
     edit("daw/scripts/daw_list.py", "    if len(found) > 1:\n", "    if False:\n")),
    ("daw list --owner matches a substring of a name",
     edit("daw/scripts/daw_list.py",
          '    return wanted in {name.lower(), email.lower(), email.split("@", 1)[0].lower()} - {""}\n',
          "    return any(wanted in x for x in (name.lower(), email.lower()))\n")),
    ("daw list drops a part with no branch",
     edit("daw/scripts/daw_list.py",
          "            listed.append(_part(repos, ticket, rec, part))\n",
          "            row = _part(repos, ticket, rec, part)\n"
          "            if row[\"phase\"] or row[\"unknown\"]:\n"
          "                listed.append(row)\n")),
    ("daw list drops a record that breaks its schema",
     edit("daw/scripts/daw_list.py", "    return listed + out\n", "    return listed\n")),
    ("daw list --repos stops at an entry with no clone",
     edit("daw/scripts/daw_list.py",
          "        listed.append(_unknown(_row(\"\", {}, entry, \"\"), why))\n",
          "        raise Failed(why)\n")),
    ("daw list --repos reads an entry's workspace registry, not its own",
     edit("daw/scripts/daw_list.py", "        if own:\n", "        if False:\n")),
    ("daw list cuts an unknown row's reason, remedy and all, at 200 characters",
     edit("daw/scripts/daw_list.py",
          '    row["unknown"] = daw_lease._clean(reason, None)',
          '    row["unknown"] = daw_lease._clean(reason)')),
    ("daw list --repos with no entry lists this registry instead",
     edit("daw/scripts/daw_list.py",
          "    if args.repos is not None and not entries:\n",
          "    if False:\n")),
    # #150: check_facts.py checks a text's facts about the code against HEAD.
    # Each rule of the checker, killed by tests/test_check_facts.py (C7).
    ("check_facts: a quote not at its line is confirmed",
     edit("daw/scripts/check_facts.py", 'if at <= len(lines) and v["text"] in lines[at - 1]:',
          "if at <= len(lines):")),
    ("check_facts: a quote once at another line is refuted instead of moved",
     edit("daw/scripts/check_facts.py",
          '            if len(found) == 1:\n                fact["state"] = "moved"\n',
          '            if False:\n                fact["state"] = "moved"\n')),
    ("check_facts: a quote not in the file passes",
     edit("daw/scripts/check_facts.py", 'refute("E-NO-TEXT", "the text is not in %s" % path)',
          'fact["state"] = "moved"')),
    ("check_facts: a quote at two other lines is read as moved",
     edit("daw/scripts/check_facts.py", "            if len(found) == 1:\n",
          "            if len(found) >= 1:\n")),
    ("check_facts: the working tree is read instead of HEAD",
     edit("daw/scripts/check_facts.py", "            blobs = read_blobs(checkout, needed)\n",
          "            blobs = {entries[p][1]: open(os.path.join(checkout, p), \"rb\").read()\n"
          "                     for p in entries if entries[p][0] in REGULAR}\n")),
    ("check_facts: a path through a link is followed",
     edit("daw/scripts/check_facts.py", "        if entry and entry[0] in (LINK, SUBMODULE):\n",
          "        if False:\n")),
    ("check_facts: a path with `..` is accepted",
     edit("daw/scripts/check_facts.py",
          '    return all(part not in ("", ".", "..") for part in path.split("/"))\n',
          '    return all(part not in ("", ".") for part in path.split("/"))\n')),
    ("check_facts: a path with a drive is accepted",
     edit("daw/scripts/check_facts.py", '    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):\n',
          '    if path.startswith("/"):\n')),
    ("check_facts: a link under a directory searched is read and not named",
     edit("daw/scripts/check_facts.py", "            if mode in REGULAR:\n                files.append(p)\n",
          "            if True:\n                files.append(p)\n")),
    ("check_facts: a text that looks like a credential is matched",
     edit("daw/scripts/check_facts.py", "            if looks_like_credential(text):\n                refuse(\"E-SECRET\"",
          "            if False:\n                refuse(\"E-SECRET\"")),
    ("check_facts: a long base64 run is not read as a credential",
     edit("daw/scripts/check_facts.py", '    r"(?=[A-Za-z0-9+/]*[0-9])[A-Za-z0-9+/]{32,}",\n',
          '    r"(?!)",\n')),
    ("check_facts: the refusal of a credential prints it",
     edit("daw/scripts/check_facts.py", 'looks like a credential, refused unread" % key)',
          'looks like a credential, refused unread: " % key + text)')),
    ("check_facts: a false assumption changes the exit code",
     edit("daw/scripts/check_facts.py", '"E-SECRET", "E-ASSUMPTION")\n',
          '"E-SECRET", "E-ASSUMPTION", "A-FALSE")\n')),
    ("check_facts: a false assumption is not reported",
     edit("daw/scripts/check_facts.py", '        if a["state"] == "false":\n', "        if False:\n")),
    ("check_facts: an assumption confirmed by a refuted fact stays confirmed",
     edit("daw/scripts/check_facts.py", '            elif cited["state"] == "refuted":\n',
          "            elif False:\n")),
    ("check_facts: an assumption confirmed with no fact is accepted",
     edit("daw/scripts/check_facts.py", '    elif state == "confirmed" and not cited:\n',
          "    elif False:\n")),
    ("check_facts: a run that could not check exits 0",
     edit("daw/scripts/check_facts.py",
          '        if any(e["code"] in UNCHECKED for e in self.errors):\n            return 2\n',
          '        if any(e["code"] in UNCHECKED for e in self.errors):\n            return 0\n')),
    ("check_facts: an absent text that appears passes",
     edit("daw/scripts/check_facts.py", "            if found:\n                refute(\"E-FOUND\"",
          "            if False:\n                refute(\"E-FOUND\"")),
    ("check_facts: an absent whose control matches nothing passes",
     edit("daw/scripts/check_facts.py", "            if not control:\n", "            if False:\n")),
    ("check_facts: a writers list that misses a file passes",
     edit("daw/scripts/check_facts.py",
          "        missing, extra = sorted(matched - listed), sorted(listed - matched)\n",
          "        missing, extra = [], sorted(listed - matched)\n")),
    ("check_facts: a writers list that names a file that does not match passes",
     edit("daw/scripts/check_facts.py",
          "        missing, extra = sorted(matched - listed), sorted(listed - matched)\n",
          "        missing, extra = sorted(matched - listed), []\n")),
    ("check_facts: a place to look that is not in HEAD is searched as empty",
     edit("daw/scripts/check_facts.py", "        if not under:\n", "        if False:\n")),
    ("check_facts: two sections with the title read as the first",
     edit("daw/scripts/check_facts.py", "    if len(starts) > 1:\n", "    if False:\n")),
    ("check_facts: an ID written twice is read twice",
     edit("daw/scripts/check_facts.py", "        if token in seen:\n", "        if False:\n")),
    ("check_facts: an unknown key is ignored",
     edit("daw/scripts/check_facts.py", "    for key in sorted(set(values) - set(wanted)):\n",
          "    for key in []:\n")),
    ("check_facts: a text over 200 characters is matched",
     edit("daw/scripts/check_facts.py", "if not text or len(text) > MAX_QUOTE or", "if not text or")),
    ("check_facts: a heading inside a fenced block ends the section",
     edit("daw/scripts/check_facts.py", "        if fence is not None:\n            continue\n", "")),
    ("check_facts: a search is read as a regular expression",
     edit("daw/scripts/check_facts.py", "            if text in line:\n",
          "            if re.search(text, line):\n")),
    ("check_facts: a checkout below the top of its repository reads the whole repository",
     edit("daw/scripts/check_facts.py",
          '        if os.path.realpath(top.decode("utf-8", "surrogateescape").strip()) != here:\n',
          '        if False:\n')),
    ("check_facts: a crash exits 1, read as a refuted fact",
     edit("daw/scripts/check_facts.py",
          '        sys.stderr.write("check_facts: could not check (%s)\\n" % type(exc).__name__)\n        return 2\n',
          '        sys.stderr.write("check_facts: could not check (%s)\\n" % type(exc).__name__)\n        return 1\n')),
    # #109: the stops are machine-readable. Each limit and each refusal of the
    # parked state has its fault, killed by tests/test_park.py (C8).
    ("a parked ticket walks forward",
     edit("daw/scripts/validate-transition.py",
          '    parked = old_state.get("parked")\n    if not isinstance(parked, dict):\n        return\n',
          '    parked = old_state.get("parked")\n    if True:\n        return\n')),
    ("validate() lets a parked ticket's forward edge through",
     edit("daw/scripts/validate-transition.py",
          "        _check_not_parked(old_state, new_state, appended, graph)\n",
          "        pass\n")),
    ("transition.py asks a parked ticket for its gates before it names the park",
     edit("daw/scripts/transition.py",
          "        vt._check_not_parked(old_state, new_state,\n",
          "        (lambda *a: None)(old_state, new_state,\n")),
    ("going back from a parked ticket is refused",
     edit("daw/scripts/validate-transition.py",
          '        if isinstance(cfg, dict) and cfg.get("clears"):\n'
          '            continue                    # going back is how a parked ticket is corrected\n',
          '        if False:\n            continue\n')),
    ("a pause of a parked ticket is refused",
     edit("daw/scripts/validate-transition.py",
          "        if src == dst or (dst == IDLE and _is_walkaway(entry)):\n            continue\n"
          "        cfg = edges.get(",
          "        if src == dst:\n            continue\n        cfg = edges.get(")),
    ("reaching IDLE keeps the ticket parked",
     edit("daw/scripts/transition.py",
          '        if new_state.get("parked") is not None and not _pause:\n'
          '            new_state["parked"] = None\n',
          '        if new_state.get("parked") is not None and not _pause:\n            pass\n')),
    ("a pause clears parked",
     edit("daw/scripts/transition.py",
          '        if new_state.get("parked") is not None and not _pause:\n',
          '        if new_state.get("parked") is not None:\n')),
    ("a write of the state clears parked",
     edit("daw/scripts/validate-transition.py",
          "        _check_parked_unchanged(old_state, new_state, appended)\n",
          "        pass\n")),
    ("validate() lets a pause clear parked",
     edit("daw/scripts/validate-transition.py",
          "            and not _is_pause(last)):\n        return\n",
          "            ):\n        return\n")),
    ("a refused config falls back to the schema's limits",
     edit("daw/scripts/daw_park.py",
          "        out = _strictest(root, daw_config)\n",
          "        out = dict(LIMIT_DEFAULTS)\n")),
    ("the agent's shell may unpark its own ticket",
     edit("daw/scripts/hook-gate.py",
          "    return bool(_UNPARK_RUN.search(command or \"\"))",
          "    return False")),
    ("an import of daw_park's unpark slips past the hook",
     edit("daw/scripts/hook-gate.py",
          "|\\bunpark\\s*\\(|\\bimport\\b[^\\n|;&]*\\bunpark\\b\")",
          "\")")),
    ("a review left by an earlier ticket counts as this one's round",
     edit("daw/scripts/daw_park.py",
          "            if began is not None and os.path.getmtime(",
          "            if False and os.path.getmtime(")),
    ("a shell write of parked passes the post hook's replay",
     edit("daw/scripts/validate-transition.py",
          "        _check_parked_journaled(new_state, state_path)\n",
          "        pass\n")),
    ("the replay lets a pause clear parked",
     edit("daw/scripts/validate-transition.py",
          "    if end.get(\"to\") == IDLE and not _is_pause(end):\n        return\n",
          "    if end.get(\"to\") == IDLE:\n        return\n")),
    ("a refused config takes a level's limits.gate-attempts over a lower one",
     edit("daw/scripts/daw_park.py",
          "                out[key] = min(out[key], value) if lowest else value\n",
          "                out[key] = value\n")),
    ("the gate counter never parks at limits.gate-attempts",
     edit("daw/scripts/daw_park.py",
          'if failures(root, ticket, "gate", key) < limit or',
          'if failures(root, ticket, "gate", key) < limit + 1000 or')),
    ("F-PRD-LOOP ignores limits.gate-attempts",
     edit("daw/scripts/validate_prd.py",
          "    _loop_rule(text, fail, ok, ceiling=daw_park.gate_limit(args.prd))\n",
          "    _loop_rule(text, fail, ok, ceiling=3)\n")),
    ("F-SPEC-LOOP ignores limits.gate-attempts",
     edit("daw/scripts/validate_spec.py",
          "    ceiling = daw_park.gate_limit(args.spec)\n", "    ceiling = 3\n")),
    ("a validator under --check counts a gate attempt",
     edit("daw/scripts/daw_park.py",
          "    if check:\n        return None\n    try:\n        repo = daw_receipt.repo_root(path)\n",
          "    if False:\n        return None\n    try:\n        repo = daw_receipt.repo_root(path)\n")),
    ("an unpark does not start its counter again",
     edit("daw/scripts/daw_park.py",
          '        if rec.get("record") == "answer" and rec.get("reason") == reset:\n',
          '        if False:\n')),
    ("the review counter never parks at limits.review-rounds",
     edit("daw/scripts/daw_park.py",
          'if failures(root, ticket, "review", key) < limit',
          'if failures(root, ticket, "review", key) < limit + 1000')),
    ("the same review written again is a new round",
     edit("daw/scripts/daw_park.py",
          "        if (key, digest) in seen:\n            continue",
          "        if False:\n            continue")),
    ("a passing review is counted as a failed round",
     edit("daw/scripts/daw_park.py",
          'record_attempt(root, ticket, "review", key, "failed" if line else "complete",',
          'record_attempt(root, ticket, "review", key, "failed",')),
    ("a run that moved nothing is complete",
     edit("daw/scripts/daw_park.py",
          '    if outcome == "complete" and phase_before == phase_after:\n',
          '    if False:\n')),
    ("the ticket's run minutes never park at limits.ticket-minutes",
     edit("daw/scripts/daw_park.py", "    if spent < minutes * 60:\n", "    if True:\n")),
    ("a repository may raise limits.gate-attempts",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["limits"]["properties"]["gate-attempts"]
               .update({"x-daw-merge": "own"}))),
    ("a repository may raise limits.review-rounds",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["limits"]["properties"]["review-rounds"]
               .update({"x-daw-merge": "own"}))),
    ("a repository may raise limits.ticket-minutes",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["limits"]["properties"]["ticket-minutes"]
               .update({"x-daw-merge": "own"}))),
    ("a limit of 0 is accepted",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["limits"]["properties"]["gate-attempts"]
               .pop("minimum"))),
    ("daw unpark leaves the ticket parked",
     edit("daw/scripts/daw_park.py",
          "        saved.append(_set_parked(wt, ticket, None))\n",
          "        saved.append(_set_parked(wt, ticket, parked))\n")),
    ("a go-back approval passes another proposal",
     edit("daw/scripts/daw_park.py",
          'r.get("approved") is True and r.get("digest") == want',
          'r.get("approved") is True')),
    ("a corrupt state reads as not parked",
     edit("daw/scripts/daw_park.py",
          "    except daw_state.Corrupt as why:\n        return corrupt(why)\n",
          "    except daw_state.Corrupt as why:\n        return None\n")),
    ("the hook's corrupt-state finding does not say the ticket is parked",
     edit("daw/scripts/hook-gate.py",
          '    lead = "%s is parked: corrupt-state. " % ticket if ticket else ""\n',
          '    lead = ""\n')),
    ("a park leaves the ticket record's row as it was",
     edit("daw/scripts/daw_park.py",
          "    if record_row:\n        _record_row(wt, ticket, reason)\n",
          "    if False:\n        _record_row(wt, ticket, reason)\n")),
    ("a verdict word that only starts with fail is a failed round",
     edit("daw/scripts/daw_park.py",
          "(?:fail|failed|failure|reject|rejected)\\b)",
          "(?:fail|failed|failure|reject|rejected))")),
    ("an abandon leaves the ticket record's row parked",
     edit("daw/scripts/transition.py",
          "        _clear_parked_row(root, old_state or {}, state)\n",
          "        pass\n")),
    ("a repaired state leaves the ticket record's row at corrupt-state",
     edit("daw/scripts/hook-gate.py",
          "            clear_corrupt_row(args.state, _ticket)\n",
          "            pass\n")),
    # #151: the family file's one reader, daw/scripts/families.py. Each rule
    # it holds has its fault here, and `tests/test_families.py` (`FAULTS`)
    # names the rules each one breaks and shows that the suite catches it.
    ("the family reader parses before it reads the version",
     edit("daw/scripts/families.py", "    wrong = _version(text)\n    if wrong:\n        return None, [wrong]\n"
             "    try:\n        root, lines = _parse(text)\n",
          "    try:\n        root, lines = _parse(text)\n        wrong = _version(text)\n"
          "        if wrong:\n            return None, [wrong]\n")),
    ("the family reader takes any version for version 1",
     edit("daw/scripts/families.py", "    wrong = _version(text)\n    if wrong:\n", "    wrong = _version(text)\n    if False:\n")),
    ("the family reader takes `version: true` for version 1",
     edit("daw/scripts/families.py", "        if type(value) is int and value == VERSION:\n", "        if value == VERSION:\n")),
    ("the family reader calls YAML it does not read a bad shape",
     edit("daw/scripts/families.py", 'return None, [_error("not-yaml-subset", lineno, why)]',
          'return None, [_error("bad-shape", lineno, why)]')),
    ("the family reader takes an unknown top-level key",
     edit("daw/scripts/families.py", "        if key not in TOP_KEYS:\n", "        if False:\n")),
    ("the family reader takes an unknown key in a family",
     edit("daw/scripts/families.py", "                if key not in FAMILY_KEYS:\n", "                if False:\n")),
    ("the family reader calls a family's bad name YAML it does not read",
     edit("daw/scripts/families.py", "        name = _bad_family_name(text, lineno)\n", "        name = None\n")),
    ("the family reader takes `..` as part of a repository's name",
     edit("daw/scripts/families.py", ' or part in (".", ".."):\n', ":\n")),
    ("the family reader takes a name that starts with `-`",
     edit("daw/scripts/families.py", ' or part.startswith("-") or', " or")),
    ("the family reader takes a full name in the other forge's shape",
     edit("daw/scripts/families.py", "        if len(parts) != len(hparts):\n", "        if False:\n")),
    ("the family reader takes a repository in two families",
     edit("daw/scripts/families.py", "                if first is not None:\n", "                if False:\n")),
    ("the family reader compares repositories with their case",
     edit("daw/scripts/families.py", "                first = seen.get(normal.lower())\n", "                first = seen.get(normal)\n")),
    ("the family reader takes a file with no version",
     edit("daw/scripts/families.py", '    if "version" not in root:\n', "    if False:\n")),
    ("the family reader takes a family with no repositories",
     edit("daw/scripts/families.py", "            if (not isinstance(repos, list) or not repos\n",
          "            if (not isinstance(repos, list)\n")),
    ("the family reader says nothing of a bare name with no holder",
     edit("daw/scripts/families.py", "    if unresolved:\n", "    if False:\n")),
    ("the family reader leaves a bare name bare",
     edit("daw/scripts/families.py", '            return "/".join(hparts[:-1] + parts)\n', "            return name\n")),
    ("the family reader prints the families in the file's order",
     edit("daw/scripts/families.py", '"families": sorted(out, key=lambda f: f["name"]),', '"families": out,')),
    ("a family without tickets takes the holder, not the file's tickets",
     edit("daw/scripts/families.py", "            own = top_tickets\n", '            own = "/".join(hparts) if hparts else None\n')),
    ("the family reader exits 0 on an invalid file",
     edit("daw/scripts/families.py", "        print(json.dumps({\"errors\": errors}, indent=2, ensure_ascii=False))\n        return 1\n",
          "        print(json.dumps({\"errors\": errors}, indent=2, ensure_ascii=False))\n        return 0\n")),
    ("the family reader exits 1 on a file it cannot read",
     edit("daw/scripts/families.py", "        print(exc, file=sys.stderr)\n        return 2\n", "        print(exc, file=sys.stderr)\n        return 1\n")),
    ("the family reader reads a file over 64 KiB",
     edit("daw/scripts/families.py", "    if len(raw) > MAX_BYTES:\n", "    if False:\n")),
    # #161: the two modes, `step-by-step` and `autopilot`, read through one
    # translator (daw_state.autonomy_mode). Each rule has its fault here, and
    # `tests/test_autonomy_modes.py` (`FAULTS`) shows the suite catches it.
    ("the translator reads the old name of autopilot as step-by-step",
     edit("daw/scripts/daw_state.py",
          'LEGACY_MODES = {"assisted": STEP_BY_STEP, "minimal": AUTOPILOT}',
          'LEGACY_MODES = {"assisted": STEP_BY_STEP, "minimal": STEP_BY_STEP}')),
    ("the translator reads an unknown mode as autopilot",
     edit("daw/scripts/daw_state.py", "    return LEGACY_MODES.get(value)\n",
          "    return LEGACY_MODES.get(value, AUTOPILOT)\n")),
    ("the translator reads no mode as autopilot",
     edit("daw/scripts/daw_state.py", "    if value is None:\n        return STEP_BY_STEP\n",
          "    if value is None:\n        return AUTOPILOT\n")),
    ("the commit gate compares the mode's text, so a ticket that kept the old name waits",
     edit("daw/scripts/hook-gate.py",
          "        if daw_state.is_autopilot(autonomy):\n            allow(args.dialect)\n",
          '        if autonomy == "autopilot":\n            allow(args.dialect)\n')),
    ("the one-arrow guard compares the mode's text, so the old name of autopilot waits",
     edit("daw/scripts/validate-transition.py",
          "    if daw_state.is_autopilot(autonomy):\n        return None\n    turn = _turn_now(root)",
          '    if autonomy == "autopilot":\n        return None\n    turn = _turn_now(root)')),
    ("a backward edge under autopilot waits for its reason like step-by-step",
     edit("daw/scripts/validate-transition.py",
          "    if daw_state.is_autopilot(autonomy):\n        return None                     # opted",
          "    if False:\n        return None                     # opted")),
    ("--autonomy stores the old name it was given",
     edit("daw/scripts/transition.py", "        args.autonomy = _mode\n", "        pass\n")),
    ("the validator refuses a ticket under way that kept an old name",
     edit("daw/scripts/validate-transition.py",
          "    if raw_new is not None and daw_state.autonomy_mode(raw_new) is None:",
          "    if raw_new is not None and raw_new not in daw_state.MODES:")),
    ("history.md marks every edge attended",
     edit("daw/scripts/validate-transition.py",
          '    return stamp if daw_state.is_autopilot(stamp) else "attended"',
          '    return "attended"')),
    ("an edge of a ticket that kept the old name is stamped with the new one",
     edit("daw/scripts/transition.py", '        entry["autonomy"] = run_auto\n',
          '        entry["autonomy"] = daw_state.autonomy_mode(run_auto)\n')),
    ("naming the mode a legacy ticket has again rewrites its stored name",
     edit("daw/scripts/transition.py",
          "isinstance(_stored, str) and daw_state.autonomy_mode(_stored) == autonomy):",
          "False):")),
    # #110: headless profiles and the runner. Each rule of daw/scripts/headless.py,
    # of the run's scope in the hooks and of the turn hook under a run, killed by
    # tests/test_headless.py (C8).
    ("a headless profile without its documentation URL passes",
     edit("adapters/claude/adapter.json",
          ',\n    "source": "https://docs.claude.com/en/docs/claude-code/headless"\n', "\n")),
    ("a stdin profile's prompt goes on the command line",
     edit("daw/scripts/headless.py", "    argv += list(profile[\"prompt_args\"])\n    return argv, prompt\n",
          "    argv += list(profile[\"prompt_args\"])\n    return argv + [prompt], None\n")),
    ("a run starts with the full-access flag without run.full-access",
     edit("daw/scripts/headless.py",
          '    argv += list(profile["full_access_args"] if full_access else profile["permission_args"])\n',
          '    argv += list(profile["full_access_args"])\n')),
    ("a run's tool starts without DAW_RUN_TICKET",
     edit("daw/scripts/headless.py", "    base[RUN_TICKET] = ticket\n", "")),
    ("a timed-out run stops the tool but not the processes it started",
     multi(edit("daw/scripts/headless.py",
                "        os.killpg(pgid, signal.SIGTERM)\n", "        proc.terminate()\n"),
           edit("daw/scripts/headless.py",
                "        os.killpg(pgid, signal.SIGKILL)\n", "        proc.kill()\n"))),
    ("a run that recorded no transition is reported complete",
     edit("daw/scripts/headless.py", "    if history_length(root, ticket) > before:\n",
          "    if True:\n")),
    ("an unverified tool starts an unattended run",
     edit("daw/scripts/headless.py", "    if hooks is not True:\n", "    if hooks is False:\n")),
    ("a run writes into another ticket's folder",
     edit("daw/scripts/daw_state.py",
          "and len(parts) >= 4 and parts[2] != ticket:\n", "and len(parts) >= 4 and False:\n")),
    ("a run writes while its ticket is in another phase",
     edit("daw/scripts/daw_state.py",
          "    if phase is not None and run_phase and phase != run_phase:\n",
          "    if False:\n")),
    ("a run moves its ticket out of a phase that is not its own",
     edit("daw/scripts/daw_state.py", "        if run_phase and src != run_phase:\n",
          "        if False:\n")),
    ("the pre hook stops asking a run's scope",
     edit("daw/scripts/validate-transition.py",
          "    if writing and daw_state.run_scope() is not None:\n", "    if False:\n")),
    ("the transition helper stops asking a run's scope",
     edit("daw/scripts/transition.py", "    if _scope:\n        print(", "    if False:\n        print(")),
    ("a runner's prompt seals the pending proposals",
     edit("daw/scripts/hook-gate.py",
          "            record_run_turn(args.repo, args.state)\n            sys.exit(0)\n",
          "            record_run_turn(args.repo, args.state)\n            seal_proposal(args.repo)\n"
          "            sys.exit(0)\n")),
    ("a runner's prompt counts as a person's turn",
     edit("daw/scripts/hook-gate.py",
          "            record_run_turn(args.repo, args.state)\n            sys.exit(0)\n",
          "            record_run_turn(args.repo, args.state)\n"
          "            open(os.path.join(args.repo or '.', '.daw-sessions', 'turn'), 'w').write('9')\n"
          "            sys.exit(0)\n")),
    ("a drop-in's runner reads the project's own adapters/",
     edit("daw/scripts/headless.py",
          "    if os.path.basename(method) == INSTALLED_METHOD:\n        return [own]\n", "")),
    ("the installer leaves the headless profiles out of .daw/",
     edit("install.sh",
          '  cp "$d/adapter.json" "$TARGET/.daw/adapters/$(basename "$d")/adapter.json"\n', "")),
    ("a run without its phase starts anyway",
     edit("daw/scripts/headless.py", '    for name, value in (("ticket", ticket), ("phase", phase)):\n',
          '    for name, value in (("ticket", ticket),):\n')),
    # #152: a new Spec lists its facts, validate_spec.py checks them, the impact
    # scan's receipt closes PLAN, and the facts are checked again once the branch
    # takes main. Each rule and gate, killed by tests/test_spec_facts.py,
    # tests/test_facts_recheck.py and tests/test_impact_scan.py (C7).
    ('#152 F-SPEC-20: a new Spec with no facts section passes',
     edit('daw/scripts/validate_spec.py',
          '    if body is None:\n        fail("F-SPEC-20", "E-SECTION:',
          '    if body is None:\n        return "none", None\n        fail("F-SPEC-20", "E-SECTION:')),
    ('#152 F-SPEC-20: a section check_facts cannot read passes',
     edit('daw/scripts/validate_spec.py',
          '    form = [e for e in report.errors if e["code"] in FACTS_FORM]\n',
          '    form = []\n')),
    ('#152 F-SPEC-20: a one-line None no longer stands for no fact',
     edit('daw/scripts/validate_spec.py',
          '    if len(content) == 1 and NO_FACTS.match(content[0]):',
          '    if False:')),
    ('#152 F-SPEC-21: a refuted fact earns the receipt',
     edit('daw/scripts/validate_spec.py',
          '        bad = [f for f in report.facts if f["state"] in ("refuted", "unverified")]',
          '        bad = []')),
    ('#152 the spec receipt drops its facts line',
     edit('daw/scripts/daw_receipt.py',
          '    if facts is not None:\n        body += "facts: %s\\n" % facts',
          '    if False:\n        body += "facts: %s\\n" % facts')),
    ('#152 F-SPEC-22: a false assumption with no decision passes',
     edit('daw/scripts/validate_spec.py',
          '        elif not DECIDED.match(answer):\n            undecided.append(aid)',
          '        elif False:\n            undecided.append(aid)')),
    ('#152 F-SPEC-22: an assumption that changes the PRD is not sent back to DEFINE',
     edit('daw/scripts/validate_spec.py',
          '        if CHANGES_PRD.match(answer):\n            back.append(aid)',
          '        if False:\n            back.append(aid)')),
    ('#152 F-SPEC-23: an unverified assumption no test settles passes',
     edit('daw/scripts/validate_spec.py',
          '    unsettled = [aid for aid in unverified if not re.search(r"\\b%s\\b" % aid, pool)]',
          '    unsettled = []')),
    ('#152 F-SPEC-24: a mitigation may rest on an unverified assumption',
     edit('daw/scripts/validate_spec.py',
          '            in_mitigation = bool(MITIGATION.search(h.group(2)))',
          '            in_mitigation = False')),
    ('#152 F-SPEC-25: an ID cited and never declared passes',
     edit('daw/scripts/validate_spec.py',
          '    undeclared = sorted(cited - declared)',
          '    undeclared = []')),
    ('#152 F-SPEC-25: a declared fact no block cites passes',
     edit('daw/scripts/validate_spec.py',
          '    uncited = sorted(declared - cited)',
          '    uncited = []')),
    ('#152 F-SPEC-26: a new piece with no Runs it part passes',
     edit('daw/scripts/validate_spec.py',
          '    if not runs:\n        missing.append("no **Runs it** part',
          '    if False:\n        missing.append("no **Runs it** part')),
    ('#152 F-SPEC-26: Runs it with no dead if passes',
     edit('daw/scripts/validate_spec.py',
          '        if not DEAD_IF.search(runs):',
          '        if False:')),
    ('#152 F-SPEC-26: a new piece with no entry-point test passes',
     edit('daw/scripts/validate_spec.py',
          '    if not any(ENTRY_POINT.search(t) for t in tests):',
          '    if False:')),
    ('#152 F-SPEC-26: a new test file counts as a piece',
     edit('daw/scripts/validate_spec.py',
          '    added = [f for f in files if NEW_FILE.search(f) and not TEST_FILE.search(f)]',
          '    added = [f for f in files if NEW_FILE.search(f)]')),
    ('#152 F-SPEC-26: a New piece label is not read',
     edit('daw/scripts/validate_spec.py',
          '    if not added and not NEW_PIECE.search(body):',
          '    if not added:')),
    ('#152 C6: a Spec approved before is held to the new rules',
     edit('daw/scripts/validate_spec.py',
          '    if daw_receipt.approved_before_facts(repo, filename=os.path.basename(args.spec)):',
          '    if False:')),
    ('#152 C6: a new Spec validated again is read as approved before',
     edit('daw/scripts/daw_receipt.py',
          '        if any(ln.startswith(line) for ln in lines[1:]):\n            return False\n        found = True',
          '        found = True')),
    ("#152 C6: another ticket's old receipt makes this Spec old",
     edit('daw/scripts/daw_receipt.py',
          '        if not lines or (names is not None and lines[0] not in names):\n            continue',
          '        if not lines:\n            continue')),
    ('#152 W-SPEC-03: a Spec that sends something is not asked how to go back',
     edit('daw/scripts/validate_spec.py',
          '        undo = NO_UNDO.search(text)',
          '        undo = None')),
    ('#152 W-SPEC-03: a Going back section is not read',
     edit('daw/scripts/validate_spec.py',
          '    elif not is_fix and facts_value is not None and not _section_body(text, GOING_BACK):',
          '    elif not is_fix and facts_value is not None:')),
    ('#152 C3: the facts at approval are not recorded',
     edit('daw/scripts/validate_spec.py',
          '        if facts_value is not None and ticket and not args.check:',
          '        if False:')),
    ('#152 C3: the same merge base is checked again',
     edit('daw/scripts/daw_facts.py',
          '    if base == data.get("base"):\n        return listed',
          '    if False:\n        return listed')),
    ('#152 C3: with no default branch the facts pass unchecked',
     edit('daw/scripts/daw_facts.py',
          '    if base is None:\n        raise CannotCheck(',
          '    if base is None:\n        return listed\n        raise CannotCheck(')),
    ('#152 C3: a fact the default branch changed is not named',
     edit('daw/scripts/daw_facts.py',
          '    stale = [{"id": f["id"], "code": f["code"] or f["state"]} for f in report.facts\n             if f["state"] not in HELD]',
          '    stale = []')),
    ('#152 C3: facts that could not be checked again pass',
     edit('daw/scripts/daw_facts.py',
          '    except CannotCheck as why:\n        return "%s. %s." % (why, SETTLE)',
          '    except CannotCheck as why:\n        return None')),
    ('#152 C3: no ticket is asked to check its facts again',
     edit('daw/scripts/daw_facts.py',
          '    return bool(ticket) and _facts_receipt(root, ticket)',
          '    return False')),
    ('#152 C3: the facts gate disappears from the hook',
     edit('daw/scripts/validate-transition.py',
          '            reason = facts_recheck_missing(root, old_state, new_state)\n            if reason:\n                return reason\n',
          '')),
    ('#152 C3: the facts gate disappears from the sanctioned helper',
     edit('daw/scripts/transition.py',
          '        _reason = _reason or vt.facts_recheck_missing(_root, old_state, new_state)\n',
          '')),
    ('#152 C3: a step back out of CODE is refused for a stale fact',
     edit('daw/scripts/validate-transition.py',
          '    if entry.get("from") not in ("CODE", "VERIFY") or entry.get("to") not in ("VERIFY",\n                                                                            "CLOSEOUT"):',
          '    if entry.get("from") not in ("CODE", "VERIFY"):')),
    ('#152 C3: daw verify passes a stale fact',
     edit('daw/scripts/daw_verify.py',
          '    if why:\n        run.add("V6-facts", FAIL, ticket, why)',
          '    if False:\n        run.add("V6-facts", FAIL, ticket, why)')),
    ('#152 C4: PLAN ends with no impact scan on disk',
     edit('daw/scripts/validate-transition.py',
          '    if not content.strip():\n        return "%s, and none is on disk. "',
          '    if not content.strip():\n        return None\n        return "%s, and none is on disk. "')),
    ('#152 C4: an impact scan with no receipt opens the edge',
     edit('daw/scripts/validate-transition.py',
          '    receipt = impact_scan.receipt_name(content)\n    if not any(',
          '    return None\n    receipt = impact_scan.receipt_name(content)\n    if not any(')),
    ('#152 C4: a scan of another version of the Spec opens the edge',
     edit('daw/scripts/validate-transition.py',
          '    why = impact_scan.header_problem(root, content, ticket)\n    if why:\n        return why + ". " + ask',
          '    why = None')),
    ('#152 C4: the scan gate accepts a scan of another file than the ticket\'s Spec',
     edit('daw/scripts/validate-transition.py',
          '    why = impact_scan.header_problem(root, content, ticket)\n',
          '    why = impact_scan.header_problem(root, content)\n')),
    ('#152 C4: the scan validator accepts a scan of another file than the ticket\'s Spec',
     edit('daw/scripts/impact_scan.py',
          '    if rel in own_specs(ticket):\n        return None',
          '    if True:\n        return None')),
    ('#152 C4: daw verify accepts a scan of another file than the ticket\'s Spec',
     edit('daw/scripts/daw_verify.py',
          '    elif why:\n        run.add("V1-receipt", FAIL, rel, why)',
          '    elif False:\n        run.add("V1-receipt", FAIL, rel, why)')),
    ('#152 C3: the facts are checked again at HEAD, where the branch rewrote them',
     edit('daw/scripts/daw_facts.py',
          '    report = run_at(os.path.join(root, *spec.split("/")), root, base)',
          '    report = check_facts.run(os.path.join(root, *spec.split("/")), root,\n                             check_facts.DEFAULT_SECTION)')),
    ('#152 C4: the impact scan gate disappears from the hook',
     edit('daw/scripts/validate-transition.py',
          '            reason = impact_scan_receipt_missing(root, old_state, new_state)\n            if reason:\n                return reason\n',
          '')),
    ('#152 C4: the impact scan gate disappears from the sanctioned helper',
     edit('daw/scripts/transition.py',
          '        _reason = _reason or vt.impact_scan_receipt_missing(_root, old_state, new_state)\n',
          '')),
    ('#152 C4: the scan validator accepts a stale digest',
     edit('daw/scripts/impact_scan.py',
          '    if now != digest:',
          '    if False:')),
    ('#152 C4: the scan validator accepts a declared ID with no line',
     edit('daw/scripts/impact_scan.py',
          '    missing = [i for i in declared if i not in data["verdicts"]]',
          '    missing = []')),
    ('#152 C4: the scan validator accepts a refuted fact',
     edit('daw/scripts/impact_scan.py',
          '    refuted = [i for i, v in sorted(data["verdicts"].items()) if v == "refuted"]',
          '    refuted = []')),
    ('#152 C4: an undeclared claim needs no reply',
     edit('daw/scripts/impact_scan.py',
          '        elif not set(ids) & replied:\n            out.append("the undeclared claim',
          '        elif False:\n            out.append("the undeclared claim')),
    ('#152 C4: a writers search judged wrong needs no reply',
     edit('daw/scripts/impact_scan.py',
          '        elif not set(ids) & replied:\n            out.append("%s\'s search is judged wrong and',
          '        elif False:\n            out.append("%s\'s search is judged wrong and')),
    ('#152 C4: a writers search nobody judged passes',
     edit('daw/scripts/impact_scan.py',
          '    unjudged = [w for w in writers if w not in judged]',
          '    unjudged = []')),
    ('#152 C4: the scan validator reads a path outside the repository',
     edit('daw/scripts/impact_scan.py',
          '    return full if full == top or full.startswith(top + os.sep) else None',
          '    return full')),
    ('#152 C4: daw verify passes a scan receipt for other content',
     edit('daw/scripts/daw_verify.py',
          '    if impact_scan.receipt_name(content) != name:',
          '    if False:')),
    ('#152 F-SPEC-21: daw verify reads the facts at HEAD, where CODE rewrote them',
     edit('daw/scripts/validate_spec.py',
          '            at=_approved_at(repo, ticket) if args.check else None)',
          '            at=None)')),
    ('#152 F-SPEC-24: any heading with "risk" inside a word is a mitigation section',
     edit('daw/scripts/validate_spec.py',
          'MITIGATION = re.compile(r"\\b(?:mitigations?|risks?|rollbacks?|riesgos?|mitigaci[oó]n(?:es)?)\\b",',
          'MITIGATION = re.compile(r"(?:mitigations?|risks?|rollbacks?|riesgos?|mitigaci[oó]n(?:es)?)",')),

    # #112: `daw run`. Each rule of daw/scripts/daw_run.py, of the approval
    # parks and of the turn `daw unpark --approve` writes, killed by
    # tests/test_daw_run.py (C7).
    ("daw run ignores the stop file",
     edit("daw/scripts/daw_run.py",
          "    return any(os.path.exists(os.path.join(base, STOP_FILE)) for base in {root, wt})\n",
          "    return False\n")),
    ("daw run does not release the ticket at its end",
     edit("daw/scripts/daw_run.py", "                daw_lease.release(root, ticket, session)\n",
          "                pass\n")),
    ("daw run writes the tool's output without redacting it",
     edit("daw/scripts/daw_run.py",
          '        text, replaced = daw_worker.redact((output or {}).get(stream) or "", env)\n',
          '        text, replaced = (output or {}).get(stream) or "", False\n')),
    ("daw run leaves a credential in a file the run wrote",
     edit("daw/scripts/daw_run.py", "            clean, replaced = daw_worker.redact_bytes(data, env)\n",
          "            clean, replaced = data, False\n")),
    ("daw run journals nothing for a run that moved nothing",
     edit("daw/scripts/daw_run.py", '    outcome = got["outcome"]\n',
          '    outcome = got["outcome"]\n    if outcome == "no_progress":\n        return None\n')),
    ("daw run takes the next arrow under step-by-step without an approval",
     edit("daw/scripts/daw_run.py", "        if took_arrow and stepwise:\n", "        if False:\n")),
    ("unpark --approve does not write the person's turn",
     edit("daw/scripts/daw_park.py",
          '    if "turn" in holder:\n        persons_turn(wt, *holder["turn"])\n', "")),
    ("unpark --approve seals a proposal changed after its park",
     edit("daw/scripts/daw_park.py", "    if now != digest:\n        return\n", "")),
    ("daw run goes on with a ticket another session owns",
     edit("daw/scripts/daw_run.py",
          "        _forget(root, session)\n        raise Refused(str(why))\n",
          "        _forget(root, session)\n")),
    ("daw run writes the person's turn itself",
     edit("daw/scripts/daw_run.py", "        if took_arrow and stepwise:\n",
          '        if took_arrow and stepwise:\n            daw_park.persons_turn(wt, "arrow", None)\n')),
    ("daw run never notices a reservation lost during the run",
     edit("daw/scripts/daw_run.py", '        if time.monotonic() - seen["at"] >= owner_every:\n',
          "        if False:\n")),
    ("a run's stop is never asked while the tool runs",
     edit("daw/scripts/headless.py", "        why = should_stop() if should_stop else None\n",
          "        why = None\n")),
    ("daw run starts a tool outside run.tools",
     edit("daw/scripts/daw_run.py",
          "    if not isinstance(allowed, list) or chosen not in allowed:\n",
          "    if not isinstance(allowed, list):\n")),
    ("an approval park seals a proposal longer than the detail it shows",
     edit("daw/scripts/daw_park.py",
          "    if len(head) + len(text.strip()) > DETAIL_MAX:\n", "    if False:\n")),
    ("daw run reports a park that did not land as made",
     edit("daw/scripts/daw_run.py", "    if why is not None:\n        raise NotParked(",
          "    if False:\n        raise NotParked(")),
    ("daw run does not park a run that timed out",
     edit("daw/scripts/daw_run.py",
          '    if outcome in ("timed_out",) and not daw_park.parked_of(wt, ticket):\n',
          "    if False:\n")),
    ("daw run leaves its live session behind when the take fails unexpectedly",
     edit("daw/scripts/daw_run.py",
          "    except BaseException:\n        _forget(root, session)\n        raise\n", "")),

    # #160: /daw-explore takes the place of the DISCOVERY tier.
    ("daw new lets a new ticket into DISCOVERY",
     edit("daw/scripts/daw_tickets.py",
          "    if tier in RETIRED:\n        raise Failed(RETIRED[tier])\n", "")),
    ("the validator lets a new ticket enter DISCOVERY",
     edit("daw/scripts/validate-transition.py",
          "    _check_retired_tier(appended, skip_edges, new_state.get(\"tier\"))\n", "")),
    ("the graph has an edge into DISCOVERY again",
     json_edit("daw/rules/transition-graph.json",
               lambda d: d["tiers"]["DISCOVERY"].update({"CLASSIFY->DISCOVERY": {"gates": []}}))),
    ("the notes are not written in the record's commit",
     edit("daw/scripts/daw_tickets.py",
          "        if notes is not None:\n            files[notes_path(ticket)] = notes\n", "")),
    ("the registry listing counts the notes as records",
     edit("daw/scripts/daw_tickets.py",
          'ask.git(root, "ls-tree", "--name-only", tip, FOLDER',
          'ask.git(root, "ls-tree", "-r", "--name-only", tip, FOLDER')),
    ("daw explore writes a proposal inside a ticket",
     edit("daw/scripts/daw_explore.py",
          "    inside = active_ticket(root)\n    if inside:\n        raise Refused(",
          "    inside = active_ticket(root)\n    if False:\n        raise Refused(")),
    ("daw explore approve creates every proposed ticket, not only the approved ones",
     edit("daw/scripts/daw_explore.py", "    for n in sorted(numbers):\n",
          "    for n in range(1, len(entries) + 1):\n")),
    ("an empty daw explore approve creates every proposed ticket",
     edit("daw/scripts/daw_explore.py",
          "    refuse_inside(root)\n    if not numbers:\n        return end(root)\n",
          "    refuse_inside(root)\n    if not numbers:\n"
          "        numbers = list(range(1, len(load(root) or []) + 1)) or [0]\n")),
    ("daw new takes its notes through a symlink",
     edit("daw/scripts/daw_tickets.py", "    if os.path.islink(path):\n", "    if False:\n")),
    ("a rerun of daw explore approve opens a second issue for the same ticket",
     edit("daw/scripts/daw_explore.py",
          "                e[\"issue\"] = str(opened)", "                pass")),
    ("daw new pushes notes read from outside the checkout",
     edit("daw/scripts/daw_tickets.py",
          "            if not inside_checkout(root, notes_file):\n",
          "            if False:\n")),
    ("daw new pushes notes read from the repository's .git directory",
     edit("daw/scripts/daw_tickets.py",
          "            return \"it is in the repository's .git directory\"\n",
          "            return None\n")),
    ("daw new pushes notes read from a gitignored file",
     edit("daw/scripts/daw_tickets.py",
          "        return \"it is ignored by git, so the repository keeps it unpublished\"\n",
          "        return None\n")),
    ("an unexpected error mid approve loses the marks of the tickets created before it",
     edit("daw/scripts/daw_explore.py",
          "            if made:\n                save(root, entries)          # an error nobody",
          "            if False:\n                save(root, entries)          # an error nobody")),
    ("an open DISCOVERY ticket can no longer close",
     json_edit("daw/rules/transition-graph.json",
               lambda d: d["tiers"]["DISCOVERY"].pop("DISCOVERY->IDLE"))),
    ("the DISCOVERY refusal blocks the resume of a paused ticket",
     edit("daw/scripts/validate-transition.py",
          "        if src == IDLE and _is_resume(entry):\n"
          "            continue                         # a paused ticket of the tier comes back\n",
          "")),

    # ── Four checks the ledger named without a reason (#184) ────────────────
    #
    # Each fired under no fault, so nothing measured whether it could fail. Each
    # can: one fault apiece makes it say its own ✗.
    #
    # The suite calls `validate-transition.py --mode pre` directly, not through
    # hook-gate.py: every other fault removes one layer of the refusal and the
    # jump is still refused by another, and the one on hook-gate.py's `except
    # Block` is never reached from here.
    ("validate-transition's own PreToolUse mode reads a Block as nothing to object to",
     edit("daw/scripts/validate-transition.py",
          '        print(f"DAW FSM blocked the write to the state: {exc}", file=sys.stderr)\n'
          '        sys.exit(2)\n',
          '        print(f"DAW FSM blocked the write to the state: {exc}", file=sys.stderr)\n'
          '        sys.exit(0)\n')),
    # The key kept is not enough: the schema refuses it as unknown, and the
    # levels refuse it as one no level may set, and either turns the check's
    # output into its sibling ("no longer reads a version 1 .daw/config.yml").
    # The defect is the retired key read and printed again, so all three go.
    ("a retired key is read as a live one again",
     multi(edit("daw/scripts/daw_config.py", "        del data[key]\n", ""),
           edit("daw/scripts/daw_config.py",
                '            if rule.get("additionalProperties", True) is False:\n',
                '            if rule.get("additionalProperties", True) is False and key not in RETIRED:\n'),
           edit("daw/scripts/daw_config.py",
                "            if level not in allowed:\n",
                "            if level not in allowed and dotted not in RETIRED:\n"))),
    # Every other fault on the template leaves at least one `SHALL` in place.
    ("the PRD template goes back to free-prose ACs, with no EARS `SHALL` anywhere",
     edit_re("skills/daw-create-prd/SKILL.md", r"SHALL", "should",
             "an EARS `SHALL`", count=0)),
    # Before #102 the boot wrote an IDLE state, which the resolver then read as
    # a ticket's.
    ("the session boot materialises an IDLE template again",
     edit("daw/scripts/session-boot.py",
          '    if not os.path.exists(path):\n        return "IDLE"\n',
          '    if not os.path.exists(path):\n'
          '        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)\n'
          '        with open(path, "w", encoding="utf-8") as fh:\n'
          '            json.dump({"phase": "IDLE", "history": []}, fh)\n'
          '        return "IDLE"\n')),
    # #183: this repository's autonomy file, which tests/test_autonomy_policy.py
    # reads itself and, with the engine at hand, asks decide() about. The
    # engine's own rules live in DiluxOne/.github and are not faulted here: the
    # test pairs each case that merges with a twin that drops one piece of
    # its evidence instead.
    ("the autonomy file lowers what the human-issue lane merges on its own to medium",
     edit(".github/autonomy.yml", "  human-issue:\n    merge: {max-risk: high, max-complexity: high}\n",
          "  human-issue:\n    merge: {max-risk: medium, max-complexity: high}\n")),
    ("the autonomy file drops the delegated lane",
     edit(".github/autonomy.yml", "  delegated:\n    merge: {max-risk: high, max-complexity: high}\n", "")),
    ("the autonomy file lowers the human-issue lane's max-complexity",
     edit(".github/autonomy.yml", "  human-issue:\n    merge: {max-risk: high, max-complexity: high}\n",
          "  human-issue:\n    merge: {max-risk: high, max-complexity: medium}\n")),

    # #115: a model per role. Each rule of daw/scripts/daw_models.py, of the
    # config's `models` and the two shapes its schema check took for them, of
    # the subagent hook on each side and of what `daw report` says, killed by
    # tests/test_models.py (C6) or tests/test_daw_config_levels.py. One fault for
    # each rule and no second one: the list ends at 2816 faults, where the
    # mutations job's matrix does.
    ("the subagent hook drops the rest of the call when it sets the model",
     edit("daw/scripts/daw_models.py", 'dict(given, **{how["field"]: chosen["model"]})',
          '{how["field"]: chosen["model"]}')),
    ("the subagent hook approves the call whose model it sets",
     edit("daw/scripts/daw_models.py", '{"hookEventName": "PreToolUse",',
          '{"hookEventName": "PreToolUse", "permissionDecision": "allow",')),
    ("a full model ID is passed to a subagent whose input takes an alias",
     edit("daw/scripts/daw_models.py", '    if subagent and model not in how["values"]:\n',
          "    if False:\n")),
    ("a mapping that is a command's option is passed as a model",
     edit("daw/scripts/daw_models.py", "    if not name_ok(model):\n", "    if False:\n")),
    ("a subagent that is not DAW's is given a role",
     edit("daw/scripts/daw_models.py", "    return AGENTS.get(name)\n",
          '    return AGENTS.get(name, "implement")\n')),
    ("a role climbs one failure early",
     edit("daw/scripts/daw_models.py", "    failed = (attempt or 1) - 1\n",
          "    failed = attempt or 0\n")),
    ("an escalation can go down",
     edit("daw/scripts/daw_models.py",
          '    larger = [s for s in SIZES[SIZES.index(size) + 1:] if s in (rule.get("escalate") or [])]\n',
          '    larger = list(rule.get("escalate") or [])\n')),
    ("a block's ladder counts every block's failures",
     edit("daw/scripts/daw_models.py", '"review", "block %d" % block) + 1', '"review", None) + 1')),
    ("a role climbs outside CODE",
     edit("daw/scripts/daw_models.py",
          'state.get("phase") != "CODE" or not state.get("ticket")', 'not state.get("ticket")')),
    ("a subagent's model is read from the ticket's committed record",
     edit("daw/scripts/daw_config.py", "    data = _level_file(path, path) or {}\n",
          "    data = load('.') or {}\n")),
    ("the journal quotes the user's file when it cannot be read",
     edit("daw/scripts/daw_models.py",
          "    except Exception:                                         # noqa: BLE001\n"
          '        return cannot or "the config cannot be read: `daw.py config show` says why"\n',
          "    except Exception as exc:                                  # noqa: BLE001\n"
          '        return cannot or "the config cannot be read: %s" % exc\n')),
    ("a tool that cannot choose a model per subagent journals one",
     multi(edit("daw/scripts/daw_models.py", "    if cannot:\n        return cannot\n", ""),
           edit("daw/scripts/daw_models.py",
                '    if subagent and model not in how["values"]:\n',
                '    if subagent and how and model not in how["values"]:\n'))),
    ("the journal of a subagent says nothing of its role's model",
     edit("daw/scripts/hook-gate.py", "            record.update(more)\n", "")),
    ("the end of a subagent forgets the model that ran",
     edit("daw/scripts/hook-gate.py",
          '            return ({"resolved_model": ran} if ran else {}), None\n',
          "            return {}, None\n")),
    ("Claude Code's hook swallows the model the gate chose",
     edit("adapters/claude/hooks/subagent.sh", "  printf '%s\\n' \"$OUT\"\n", "  :\n")),
    ("OpenCode's plugin does not say which tool its subagent runs on",
     edit("adapters/opencode/plugin/daw.js",
          '                               "--tool", "opencode", "--graph", graph,',
          '                               "--graph", graph,')),
    ("daw run starts every phase on the tool's own model",
     edit("daw/scripts/daw_run.py", "ticket, phase, prompt, model=model, env=env,",
          "ticket, phase, prompt, env=env,")),
    ("the session that coordinates CODE takes the implementer's model",
     edit("daw/scripts/daw_models.py",
          '            role = "implement" if cannot_choose(tool) else None\n',
          '            role = "implement"\n')),
    ("a run's attempt does not say its model",
     edit("daw/scripts/daw_run.py", "phase, chosen=chosen)", "phase)")),
    ("a repository moves a role's `size` and `after` against the organization",
     json_edit("daw/config.schema.json", _models_free)),
    ("an `escalate` holds a size `allowed` leaves out",
     edit("daw/scripts/daw_config.py", '        if "x-daw-allowed-in" in rule:\n            _allowed(',
          '        if rule.get("x-daw-merge") == "allowed-in":\n            _allowed(')),
    ("a list the user level may set decides what is allowed",
     edit("daw/scripts/daw_config.py",
          '        and "organization" in levels and "user" not in levels)\n',
          '        and "organization" in levels)\n')),
    ("a user's file sets `models.roles`, and a repository `models.sizes`",
     json_edit("daw/config.schema.json", lambda d: _models_levels(d["properties"]["models"]))),
    ("daw report does not say what was not chosen",
     edit("daw/scripts/daw.py", "    return list(roles.values()), rows\n",
          "    return list(roles.values()), []\n")),
    # ── #118: a spec's blocks declare their order, and CODE runs them at once ──
    # One fault for each rule, killed by tests/test_spec_blocks.py,
    # tests/test_block_scope.py, tests/test_parallel_blocks.py or
    # tests/test_daw_config_levels.py (the names are in tests/test_mutation_coverage.py).
    ("#118 F-SPEC-11: a block that does not say what it waits for passes",
     edit("daw/scripts/validate_spec.py", "    if unread:\n", "    if False:\n")),
    ("#118 F-SPEC-11: a block with two `Depends on:` lines is read by its first",
     edit("daw/scripts/block_graph.py", "    if len(found) > 1:\n", "    if False:\n")),
    ("#118 F-SPEC-11: a spec approved before is asked for the line",
     edit("daw/scripts/validate_spec.py", "    if not is_fix and not daw_receipt.approved_before_depends(\n"
          "            repo, os.path.basename(args.spec)):\n", "    if not is_fix:\n")),
    ("#118 F-SPEC-11: the receipt does not say the blocks declare an order",
     edit("daw/scripts/validate_spec.py", "depends=depends_value,\n", "depends=None,\n")),
    ("#118 F-SPEC-11: daw verify does not compare the blocks a Spec's receipt counts",
     edit("daw/scripts/daw_verify.py",
          '    for key in ("tier", "openspec", "facts", "tests", "depends", "levels"):\n',
          '    for key in ("tier", "openspec", "facts", "tests", "levels"):\n')),
    ("#118 F-SPEC-17: a dependency on a block the spec does not have passes",
     edit("daw/scripts/validate_spec.py", "    if lost:\n", "    if False:\n")),
    ("#118 F-SPEC-17: a block number declared twice passes",
     edit("daw/scripts/block_graph.py", "if numbers.count(n) > 1})", "if numbers.count(n) > 2})")),
    ("#118 F-SPEC-18: a cycle passes",
     edit("daw/scripts/validate_spec.py", "    if loop:\n", "    if False:\n")),
    ("#118 F-SPEC-19: two blocks that may run at once list the same file",
     edit("daw/scripts/validate_spec.py", "        if shared:\n", "        if False:\n")),
    ("#118 F-SPEC-19: an order through another block is not one",
     edit("daw/scripts/block_graph.py", "                todo += edges[t]\n", "")),
    ("#118 F-SPEC-19: another spelling of a path is another file",
     edit("daw/scripts/block_graph.py",
          '    return posixpath.normpath(path.replace("\\\\", "/"))\n', "    return path\n")),
    ("#118 setting: a repository says how many blocks run at once",
     json_edit("daw/config.schema.json", lambda d: _models_levels(d["properties"]["parallel"]))),
    ("#118 setting: a person runs more blocks at once than the organization allows",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["parallel"]["properties"]["blocks"]
               .update({"x-daw-merge": "own"}))),
    ("#118 scope: a block's run writes any file of the ticket",
     edit("daw/scripts/validate-transition.py",
          "        reason = block_scope_denied(root, targets, lexicals)\n", "        reason = None\n")),
    ("#118 scope: a block's run writes outside the repository, another block's worktree say",
     edit("daw/scripts/validate-transition.py",
          "            if _outside_repo(path, root) or rel not in files:\n",
          "            if not _outside_repo(path, root) and rel not in files:\n")),
    ("#118 scope: a link leads a block's write into another block's file",
     edit("daw/scripts/validate-transition.py",
          '        for path in (target, lexical):\n            rel = os.path.relpath(path, root)',
          '        for path in (lexical,):\n            rel = os.path.relpath(path, root)')),
    ("#118 scope: a value that names no block is no scope at all",
     edit("daw/scripts/validate-transition.py",
          '        return head + ", and that is not the number of a block, so no write can be its own."\n',
          "        return None\n")),
    ("#118 scope: a block's run moves its ticket",
     edit("daw/scripts/daw_state.py", "    if block is None:\n        return None\n    return (\"this run",
          "    if True:\n        return None\n    return (\"this run")),
    ("#118 slots: more blocks run at once than `parallel.blocks`",
     edit("daw/scripts/daw_blocks.py", "            if len(self.running) + len(self.ready) >= self.most:\n",
          "            if False:\n")),
    ("#118 order: a block starts before the ones it depends on are integrated",
     edit("daw/scripts/daw_blocks.py",
          '            if not set(self.blocks[n]["depends"]) <= self.done:\n', "            if False:\n")),
    ("#118 conflict: the next attempt starts from the old commit",
     edit("daw/scripts/daw_blocks.py", "        self.kept.discard(n)\n", "        self.kept.add(n)\n")),
    ("#118 conflict: the merge that failed is left in the ticket's checkout",
     edit("daw/scripts/daw_blocks.py",
          '        if not merged.yes:\n'
          '            self._undo(before)\n',
          '        if not merged.yes:\n')),
    ("#118 conflict: what the last attempt did is lost with its worktree",
     edit("daw/scripts/daw_blocks.py",
          '                    self._hand_on(n, base.line)\n',
          '                    pass\n')),
    ("#118 counters: a failed attempt is no round of its block",
     edit("daw/scripts/daw_blocks.py",
          "        if daw_park.record_round(self.wt, self.ticket, n, line, digest=digest):\n",
          "        if daw_park.record_round(self.wt, self.ticket, n, None, digest=digest):\n")),
    ("#118 counters: every block climbs the first one's ladder",
     edit("daw/scripts/daw_models.py", "role, subagent=False, block=block)",
          "role, subagent=False, block=1)")),
    ("#118 counters: the minutes of a block's runs are not the ticket's",
     edit("daw/scripts/daw_park.py", "    if over is None or _currently_parked(root, ticket):\n",
          "    if True:\n")),
    ("#118 counters: a block starts after the ticket is parked",
     edit("daw/scripts/daw_blocks.py", "                if self.end is None:\n                    self._start()\n",
          "                self._start()\n")),
    ("#118 final: the blocks are never tested together",
     edit("daw/scripts/daw_blocks.py", "len(self.done) == len(self.order) and self._final():",
          "len(self.done) == len(self.order):")),
    ("#118 final: a block whose test fails once they are together does not go back",
     edit("daw/scripts/daw_blocks.py", "            if why.number is None:\n", "            if True:\n")),
    ("#118 final: required tests that could not start are taken as done",
     edit("daw/scripts/daw_blocks.py",
          '            if self.local.get("required") is True:\n                daw_run._must_park(',
          "            if False:\n                daw_run._must_park(")),
    ("#118 final: tests that could not start leave no receipt",
     edit("daw/scripts/daw_tests.py", "        for block in all_blocks:\n            _skip(",
          "        for block in ():\n            _skip(")),
    ("#118 landing: a file the block does not list is integrated",
     multi(edit("daw/scripts/daw_blocks.py", "        if extra:\n", "        if False:\n"),
           edit("daw/scripts/daw_blocks.py", "        if wrong:\n", "        if False:\n"))),
    ("#118 landing: what a reviewer changed is integrated",
     edit("daw/scripts/daw_blocks.py",
          "            self._put_back(tree, commit, self._changed(tree, commit))\n            passed",
          "            passed")),
    ("#118 landing: a review with no verdict passes",
     edit("daw/scripts/daw_blocks.py", '    return False, "%s: FAIL — %s" % (who, "its verdict',
          '    return True, "%s: FAIL — %s" % (who, "its verdict')),
    ("#118 landing: a block is integrated under step-by-step with nobody's approval",
     edit("daw/scripts/daw_blocks.py",
          "                if not self._sealed(self._message(n)):\n", "                if False:\n")),
    ("#118 start: an integrated block is implemented again",
     edit("daw/scripts/daw_blocks.py", '            if r["record"] == INTEGRATED:\n',
          "            if False:\n")),
    ("#118 start: a block whose text changed since is taken as done",
     edit("daw/scripts/daw_blocks.py",
          '            if r.get("digest") != self.blocks[n]["digest"]:\n', "            if False:\n")),
    ("#118 start: a closeout left uncommitted refuses blocks that are all integrated",
     edit("daw/scripts/daw_blocks.py", "        if len(self.done) < len(self.order):\n",
          "        if True:\n")),
    ("#118 start: a block that goes back starts over work that is not committed",
     edit("daw/scripts/daw_blocks.py",
          "            self._check_start()           # a block that goes back may meet a closeout's work\n",
          "")),
    ("#118 start: the blocks run in worktrees that have no hooks",
     edit("daw/scripts/daw_blocks.py", "        if lacks:\n", "        if False:\n")),
    ("#118 start: the hooks of a block's run judge the ticket's checkout",
     edit("daw/scripts/daw_blocks.py", '        env.pop("CLAUDE_PROJECT_DIR", None)\n', "")),
    # ── #207: a ticket's change is applied and archived by DAW ───────────────
    # One fault for each rule, killed by tests/test_specs_apply.py,
    # tests/test_specs_verify.py, tests/test_specs_upgrade.py,
    # tests/test_specs_merge.py or tests/test_openspec_seal.py.
    ("#207: a change adds a requirement the description already has",
     edit("daw/scripts/daw_specs.py", "        if doc.find(name) is not None:\n            raise _refused(capability, name, \"%s names a requirement %s already has\"",
          "        if False:\n            raise _refused(capability, name, \"%s names a requirement %s already has\"")),
    ("#207: a change that modifies a requirement twice keeps the last text only",
     edit("daw/scripts/daw_specs.py", "        if name in modified:\n", "        if False:\n")),
    ("#207: a requirement with only a number for a name is written",
     edit("daw/scripts/daw_specs.py", "    if not name:\n        raise _refused(capability, header,",
          "    if False:\n        raise _refused(capability, header,")),
    ("#207: a RENAMED section with no pair in it renames nothing and says nothing",
     edit("daw/scripts/daw_change.py", 'for p in (pairs or [{"from": None, "to": None}]))',
          "for p in pairs)")),
    ("#207: the ticket's own numbers are written in the descriptions",
     edit("daw/scripts/daw_change.py", "    return m.group(2).strip() if m else head\n",
          "    return head\n")),
    ("#207: a heading inside a code fence cuts the requirement it is in",
     edit("daw/scripts/daw_change.py", "                    out[i:j + 1] = [True] * (j + 1 - i)\n", "")),
    ("#207: a commit git cannot read is a capability with no description",
     edit("daw/scripts/daw_specs.py",
          '    _commit_at(root, base, "read the commit %s, where the descriptions are read" % base)\n',
          '    try:\n'
          '        _commit_at(root, base, "read the commit %s, where the descriptions are read" % base)\n'
          '    except SpecsUnknown:\n'
          '        return None\n')),
    ("#207: a blob git lost is a capability with no description",
     edit("daw/scripts/daw_specs.py",
          '    return _git(root, "read %s at %s" % (rel, base), "cat-file", "blob", sha).out\n',
          '    try:\n'
          '        return _git(root, "read %s at %s" % (rel, base), "cat-file", "blob", sha).out\n'
          '    except SpecsUnknown:\n'
          '        return None\n')),
    ("#207: the step writes over a description somebody edited",
     edit("daw/scripts/daw_specs.py", "        if text not in (before[cap], after[cap]):\n",
          "        if False:\n")),
    ("#207: the step writes through a symlink",
     edit("daw/scripts/daw_specs.py", "        if os.path.islink(os.path.join(root, *parts[:n])):\n",
          "        if False:\n")),
    ("#207: the step runs where git ignores openspec/",
     edit("daw/scripts/daw_specs.py",
          '    if got.yes:\n'
          '        raise SpecsRefused("git ignores',
          '    if False:\n'
          '        raise SpecsRefused("git ignores')),
    ("#207: a run after a cut one is undone to the half-done tree",
     edit("daw/scripts/daw_specs.py",
          "    resumed = done or place != change or os.path.lexists(_receipt_path(root, ticket))\n",
          "    resumed = False\n")),
    ("#207: an archived folder does not keep its first date",
     edit("daw/scripts/daw_specs.py", "    target = place if place != change else \"/\".join(",
          "    target = \"/\".join(")),
    ("#207: a run after a cut one witnesses its receipt twice",
     edit("daw/scripts/daw_specs.py",
          "    if daw_tests.read_named(root, ticket, RECEIPT) != body:\n        daw_tests",
          "    if True:\n        daw_tests")),
    ("#207: a step that fails halfway leaves what it wrote",
     edit("daw/scripts/daw_specs.py",
          "        _stage(root, paths)\n    except BaseException as exc:\n        left = undo()\n",
          "        _stage(root, paths)\n    except BaseException as exc:\n        left = None\n")),
    ("#207: the step does not stage what it wrote",
     edit("daw/scripts/daw_specs.py",
          "        _stage(root, paths)\n    except BaseException as exc:\n",
          "    except BaseException as exc:\n")),
    ("#207: the undo leaves the index as the step left it",
     edit("daw/scripts/daw_specs.py", "        parts += [(\"the index\", self._index),\n",
          "        parts += [\n")),
    ("#207: going back drops an edit made after the step",
     edit("daw/scripts/daw_specs.py", "        if now not in known:\n",
          "        if False:\n")),
    ("#207: going back trusts a receipt nobody witnessed",
     edit("daw/scripts/daw_specs.py",
          "    body = daw_tests.read_named(root, ticket, RECEIPT)\n    if body is not None",
          "    body = json.loads(receipt) if receipt else None\n    if body is not None")),
    ("#207: the step runs for a ticket classified before it",
     edit("daw/scripts/daw_specs.py",
          "    return isinstance(state, dict) and state.get(\"specs\") == DAW\n",
          "    return isinstance(state, dict)\n")),
    ("#207: daw verify takes a specs receipt of any shape",
     edit("daw/scripts/daw_specs.py", "    why = _malformed(body)\n    if why:\n        return why\n", "")),
    ("#207: daw verify takes another change's specs receipt",
     edit("daw/scripts/daw_specs.py", "        if body[\"change\"] != change:\n            return \"it is of",
          "        if False:\n            return \"it is of")),
    ("#207: daw verify does not ask where the change was archived",
     edit("daw/scripts/daw_specs.py", "        if body[\"archived\"] != place:\n", "        if False:\n")),
    ("#207: daw verify takes an archived change edited after it was applied",
     edit("daw/scripts/daw_specs.py",
          "        if body[\"change_sha256\"] != _digest(daw_receipt.change_sealed(root, change)):\n",
          "        if False:\n")),
    ("#207: daw verify takes a specs receipt the journal does not witness",
     edit("daw/scripts/daw_specs.py",
          "    if daw_tests.read_named(root, ticket, RECEIPT) != body:\n        return (",
          "    if False:\n        return (")),
    ("#207: the edge into CLOSEOUT applies nothing",
     edit("daw/scripts/transition.py", "        name = \"run_step\"\n", "        return None\n")),
    ("#207: going back from CLOSEOUT leaves the change applied",
     edit("daw/scripts/transition.py", "        name = \"revert_step\"\n", "        return None\n")),
    ("#207: a transition that does not land leaves the change applied",
     edit("daw/scripts/transition.py", "    while held:\n", "    while False:\n")),
    ("#207: a new FEATURE does not record `specs`",
     edit("daw/scripts/transition.py", "                new_state[\"specs\"] = \"daw\"\n",
          "                pass\n")),
    ("#207: a DISCOVERY ticket records `specs`, which no step serves",
     edit("daw/scripts/transition.py",
          "            if in_folder and vt.specs_owed(new_state.get(\"tier\")):\n",
          "            if in_folder:\n")),
    ("#207: a ticket in the legacy state file records `specs`",
     edit("daw/scripts/transition.py",
          "            if in_folder and vt.specs_owed(new_state.get(\"tier\")):\n",
          "            if vt.specs_owed(new_state.get(\"tier\")):\n")),
    ("#207: a resumed ticket loses its `specs`",
     edit("daw/scripts/transition.py",
          "        new_state[\"specs\"] = vt.reentry_specs(history, len(history), entry)\n", "")),
    ("#207: the hook lets `specs` be dropped or changed mid-ticket",
     edit("daw/scripts/validate-transition.py",
          "    _check_specs(old_state, new_state, appended, old_h)\n", "")),
    ("#207: the hook lets `specs` be dropped on the way back from a pause",
     edit("daw/scripts/validate-transition.py",
          "    if new_state.get(\"phase\", IDLE) == IDLE:\n        return                       # at IDLE `_check_idle_invariant` demands null\n",
          "    if new_state.get(\"phase\", IDLE) == IDLE or old_specs == raw_new:\n        return\n")),
    ("#207: an IDLE state may keep `specs`",
     edit("daw/scripts/validate-transition.py", "    if new_state.get(\"specs\") is not None:\n        raise Block(\n",
          "    if False:\n        raise Block(\n")),
    ("#207: a FEATURE may leave CLASSIFY with no `specs`",
     edit("daw/scripts/validate-transition.py",
          "    if (new_state.get(\"specs\") == \"daw\" or not new_state.get(\"ticket\")\n",
          "    if (True or not new_state.get(\"ticket\")\n")),
    ("#207: the hook does not ask for `specs` on the edge out of CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "            reason = specs_missing(root, old_state, new_state, state_path)\n",
          "            reason = None\n")),
    ("#207: the commit gate does not see a new file of openspec/",
     edit("daw/scripts/validate-transition.py",
          '"--untracked-files=all", "--", "openspec"',
          '"--untracked-files=no", "--", "openspec"')),
    ("#207: the commit gate asks for openspec/ of a ticket classified before",
     edit("daw/scripts/validate-transition.py",
          "    if state.get(\"specs\") != \"daw\":\n        return None\n", "")),
    ("#207: a change open and archived at once is read from one of the two",
     edit("daw/scripts/daw_change.py", "    if len(places) > 1:\n", "    if False:\n")),
    ("#207: a ticket's change is lost once it is archived",
     edit("daw/scripts/daw_change.py", "    for entry, name in _archived(root):\n        if name.startswith(prefix)",
          "    for entry, name in ():\n        if name.startswith(prefix)")),
    ("#207: archiving a change drops the approvals that seal it",
     edit("daw/scripts/daw_receipt.py",
          "            relp = change + \"/\" + os.path.relpath(p, folder).replace(os.sep, \"/\")\n",
          "            relp = os.path.relpath(p, root).replace(os.sep, \"/\")\n")),
    # ── #208: the change, applied again over what the default branch has ─────
    # One fault for each rule, killed by tests/test_specs_merge.py.
    ("#208: the changes under a ticket are applied in the order of their IDs",
     edit("daw/scripts/daw_specs.py", "        found.append((_witnessed(root, other)[0], other))\n",
          "        found.append((\"\", other))\n")),
    ("#208: a change the base has already is applied again",
     edit("daw/scripts/daw_specs.py", "    names = _archived_here(root, ticket, base) - _archived_at(root, base)\n",
          "    names = _archived_here(root, ticket, base)\n")),
    ("#208: an older base counts what the branch took later",
     edit("daw/scripts/daw_specs.py", "        if out.strip():\n            return _archived_at(root, out.decode(\"ascii\").strip())\n",
          "")),
    ("#208: a receipt under this ticket that nobody witnessed is used",
     edit("daw/scripts/daw_specs.py", "        why = receipt_problem(root, other)\n        if why:\n",
          "        why = receipt_problem(root, other)\n        if False:\n")),
    ("#208: a change archived under this ticket with no receipt is passed over",
     edit("daw/scripts/daw_specs.py", "                   for c in capabilities):\n",
          "                   for c in ()):\n")),
    ("#208: a change under this ticket is written over what the default branch changed",
     edit("daw/scripts/daw_specs.py", "            if check:\n",
          "            if False:\n")),
    ("#208: the edge that approves a change does not record what it was approved against",
     edit("daw/scripts/transition.py", "        return daw_specs.approval_line(root, ticket, new_state)\n",
          "        return None\n")),
    ("#208: a commit git cannot read is recorded as what was approved",
     edit("daw/scripts/daw_specs.py",
          '    commit = _commit_at(root, "HEAD", "read HEAD, the commit the change is approved against")\n',
          '    commit = "HEAD"\n')),
    ("#208: an approval that leaves a requirement out is taken",
     edit("daw/scripts/daw_specs.py", "        if not (isinstance(held, dict)\n",
          "        if False and not (isinstance(held, dict)\n")),
    ("#208: a ticket approved before this is compared with nothing",
     edit("daw/scripts/daw_specs.py", "change, commits[-1]), change) if commits else None\n",
          "change, commits[-1]), change) if False else None\n")),
    ("#208: an approval of the change as it was before counts for it as it is",
     edit("daw/scripts/daw_specs.py", "             and r.get(\"change_sha256\") == sealed]\n",
          "             ]\n")),
    ("#208: a requirement both tickets changed is written over",
     edit("daw/scripts/daw_specs.py", "    if found:\n        raise SpecsConflict(found)\n",
          "    if False:\n        raise SpecsConflict(found)\n")),
    ("#208: a name both tickets added is no conflict",
     edit("daw/scripts/daw_specs.py", "                    and not (new and now[name] is None)):\n",
          "                    and not new):\n")),
    ("#208: only one of the requirements in conflict is shown",
     edit("daw/scripts/daw_specs.py", "        for c in self.conflicts:\n",
          "        for c in self.conflicts[:1]:\n")),
    ("#208: a conflict does not show what is there now",
     edit("daw/scripts/daw_specs.py", "                    \"--- there now\", c[\"now\"] or \"(not there any more)\",\n",
          "")),
    ("#208: a conflict shows a credential and drives the terminal",
     edit("daw/scripts/daw_specs.py", "        return shown(\"\\n\".join(out + [\"\", self.how]))\n",
          "        return \"\\n\".join(out + [\"\", self.how])\n")),
    ("#208: what the command prints can drive the terminal",
     edit("daw/scripts/daw_specs.py", "    return \"\".join(c for c in daw_worker.scrub(text)\n                   if c in \"\\n\\t\" or unicodedata.category(c) != \"Cc\")\n",
          "    return daw_worker.scrub(text)\n")),
    ("#208: in an open merge the descriptions are read at the old base",
     edit("daw/scripts/daw_specs.py", "    if head is None:\n        return base, against, False\n",
          "    if True:\n        return base, against, head is not None\n")),
    ("#208: a merge of two branches at once is taken for one",
     edit("daw/scripts/daw_specs.py", "    if len(heads) > 1:\n",
          "    if False:\n")),
    ("#208: a merge older than what the branch took is taken",
     edit("daw/scripts/daw_specs.py",
          '    if not _git(root, "compare the open merge with',
          '    if False and not _git(root, "compare the open merge with')),
    ("#208: daw specs apply writes over an edit nobody committed",
     edit("daw/scripts/daw_specs.py", "not staged if merging else text != _at_commit(root, \"HEAD\", rel)):\n",
          "not staged if merging else False):\n")),
    ("#208: daw specs apply writes over an edit made in an open merge",
     edit("daw/scripts/daw_specs.py", "not staged if merging else text != _at_commit(root, \"HEAD\", rel)):\n",
          "False if merging else text != _at_commit(root, \"HEAD\", rel)):\n")),
    ("#208: before CLOSEOUT the change is written in the descriptions",
     edit("daw/scripts/daw_specs.py", "    target = after if applied else before\n",
          "    target = after\n")),
    ("#208: the receipt is written again once the pull request is open",
     edit("daw/scripts/daw_specs.py", "    open_still = (state[\"phase\"] != daw_state.IDLE\n                  and (state.get(\"gates\") or {}).get(\"pr\") is not True)\n",
          "    open_still = True\n")),
    ("#208: the receipt keeps the base the branch left behind",
     edit("daw/scripts/daw_specs.py", "    renew = ours and daw_tests",
          "    renew = False and daw_tests")),
    ("#208: a closed ticket's descriptions are nobody's",
     edit("daw/scripts/daw_specs.py", "    return dict(state, specs=last.get(\"specs\"), tier=last.get(\"tier\"))\n",
          "    return state\n")),
    ("#208: a receipt written to fit an edited change is witnessed",
     edit("daw/scripts/daw_specs.py", "        return held == body and was[\"change_sha256\"] == body[\"change_sha256\"]\n",
          "        return held == body\n")),
    ("#208: daw specs apply leaves git's conflict on what it wrote",
     edit("daw/scripts/daw_specs.py", "                raise SpecsUnknown(\"the receipt %s did not land: %s\" % (RECEIPT, why))\n        _stage(root, paths)\n    except BaseException as exc:\n        left = undo()\n        if isinstance(exc, (OSError, SpecsUnknown)):\n            raise SpecsUnknown(\"%s%s\" % (exc, \"; and DAW \" + left if left else \"\"))\n        raise\n    done[\"written\"] = paths\n",
          "                raise SpecsUnknown(\"the receipt %s did not land: %s\" % (RECEIPT, why))\n    except BaseException as exc:\n        left = undo()\n        if isinstance(exc, (OSError, SpecsUnknown)):\n            raise SpecsUnknown(\"%s%s\" % (exc, \"; and DAW \" + left if left else \"\"))\n        raise\n    done[\"written\"] = paths\n")),
    ("#208: daw specs apply that fails halfway leaves what it wrote",
     edit("daw/scripts/daw_specs.py", "        left = undo()\n        if isinstance(exc, (OSError, SpecsUnknown)):\n            raise SpecsUnknown(\"%s%s\" % (exc, \"; and DAW \" + left if left else \"\"))\n        raise\n    done[\"written\"] = paths\n",
          "        left = None\n        if isinstance(exc, (OSError, SpecsUnknown)):\n            raise SpecsUnknown(\"%s%s\" % (exc, \"; and DAW \" + left if left else \"\"))\n        raise\n    done[\"written\"] = paths\n")),
    ("#208: going back drops what the default branch brought",
     edit("daw/scripts/daw_specs.py",
          '    base = _merge_base(root)[0] or body["base"]\n',
          '    base = body["base"]\n')),
    ("#208: a refused daw specs apply exits 0",
     edit("daw/scripts/daw.py", "        print(\"daw specs apply: nothing was written: %s\" % daw_specs.shown(str(why)),\n              file=sys.stderr)\n        return 2\n",
          "        print(\"daw specs apply: nothing was written: %s\" % daw_specs.shown(str(why)),\n              file=sys.stderr)\n        return 0\n")),
    ("#208: daw specs apply does not wait for a transition to end",
     edit("daw/scripts/daw.py", "        if ticket:\n            transition._take_state_lock(",
          "        if False:\n            transition._take_state_lock(")),
    # ── #209: `daw verify` recomputes the descriptions ──────────────────────
    # One fault for each rule, killed by tests/test_specs_verify.py,
    # tests/test_specs_merge.py or tests/test_daw_verify.py.
    ("#209: the step's receipt may be missing at CLOSEOUT",
     edit("daw/scripts/daw_specs.py", "    if body is None and at == \"CLOSEOUT\":\n",
          "    if False:\n")),
    ("#209: closing the ticket lets its receipt go",
     edit("daw/scripts/daw_specs.py", "    at = state[\"phase\"] if state[\"phase\"] != daw_state.IDLE else _last_entry(state).get(\"from\")\n",
          "    at = state[\"phase\"]\n")),
    ("#209: a receipt of any shape is recomputed",
     edit("daw/scripts/daw_specs.py", "    if why:\n        raise SpecsRefused(why)\n    return body\n",
          "    return body\n")),
    ("#209: a receipt of another change is recomputed",
     edit("daw/scripts/daw_specs.py", "        if body[\"change\"] != change:\n            fail(",
          "        if False:\n            fail(")),
    ("#209: an archived change edited after it was applied is recomputed",
     edit("daw/scripts/daw_specs.py", "        if _digest(daw_receipt.change_sealed(root, change)) == body[\"change_sha256\"]:\n            return []\n",
          "        if True:\n            return []\n")),
    ("#209: the edited file of an archived change is not named",
     edit("daw/scripts/daw_specs.py", "    if was is None:\n        return [(place, \"it is not",
          "    if True:\n        return [(place, \"it is not")),
    ("#209: a commit's files are sealed in another order than the disk's",
     edit("daw/scripts/daw_specs.py", "    return sorted(files, key=walked)\n",
          "    return sorted(files)\n")),
    ("#209: a receipt that does not recompute at its own base passes",
     edit("daw/scripts/daw_specs.py", "        if why:\n            fail(receipt, \"it is not what",
          "        if False:\n            fail(receipt, \"it is not what")),
    ("#209: a rebase makes an honest receipt a forged one",
     edit("daw/scripts/daw_specs.py", "    for without in [set()] + [names for names in (set(filter(younger, landed)), landed) if names]:\n",
          "    for without in [set(filter(younger, landed))]:\n")),
    ("#209: a rebase takes the ticket under this one out of its receipt",
     edit("daw/scripts/daw_specs.py", "    for without in [set()] + [names for names in (set(filter(younger, landed)), landed) if names]:\n",
          "    for without in [set(), landed]:\n")),
    ("#209: a description that is not what the changes make passes",
     edit("daw/scripts/daw_specs.py", "            if (None if raw is None else _text(raw, rel)) != text:\n",
          "            if False:\n")),
    ("#209: a description no change touches may be edited",
     edit("daw/scripts/daw_specs.py", "    for capability in sorted(changed.difference(own)):\n",
          "    for capability in ():\n")),
    ("#209: a description nobody committed yet is not seen",
     edit("daw/scripts/daw_specs.py", "                 (\"ls-files\", \"--others\", \"--exclude-standard\", \"-z\")):\n",
          "                 ):\n")),
    ("#209: before CLOSEOUT the ticket's change is expected in the descriptions",
     edit("daw/scripts/daw_specs.py", "        if body is None or parsed is None or landed:\n",
          "        if parsed is None or landed:\n")),
    ("#209: a ticket already merged is applied once more over the default branch",
     edit("daw/scripts/daw_specs.py", "        if body is None or parsed is None or landed:\n",
          "        if body is None or parsed is None:\n")),
    ("#209: a stale description does not name daw specs apply as its way out",
     edit("daw/scripts/daw_specs.py", "        if _digest(text) != body[\"specs\"].get(rel, {}).get(\"after\"):\n",
          "        if False:\n")),
    ("#209: a requirement two tickets changed passes",
     edit("daw/scripts/daw_specs.py", "    except SpecsConflict as why:\n        conflict(why)\n        want = {}\n",
          "    except SpecsConflict as why:\n        want = {}\n")),
    ("#209: a row carries the texts of the requirements in conflict",
     edit("daw/scripts/daw_specs.py", "    if not isinstance(why, SpecsConflict):\n        return str(why)\n",
          "    if True:\n        return str(why)\n")),
    ("#209: an older change archived by hand is behind its description",
     edit("daw/scripts/daw_specs.py", "            fail(description_path(capability), \"no change behind it: %s\" % why)\n",
          "            pass\n")),
    ("#209: a description that is a symlink passes",
     edit("daw/scripts/daw_specs.py", "        except SpecsRefused as why:\n            fail(rel, str(why))\n",
          "        except SpecsRefused as why:\n            pass\n")),
    ("#209: the ticket under this one is not named over its description",
     edit("daw/scripts/daw_specs.py", "    if under:\n",
          "    if False:\n")),
    ("#209: a refusal that names no file passes",
     edit("daw/scripts/daw_specs.py", "            fail(subject, _said(why))\n",
          "            rows.append((PASS, subject, _said(why)))\n")),
    ("#209: what git cannot answer passes V7",
     edit("daw/scripts/daw_specs.py", "        rows.append((NO_VERDICT, ticket, str(why)))\n",
          "        rows.append((PASS, ticket, str(why)))\n")),
    ("#209: a requirement's name writes a row of its own",
     edit("daw/scripts/daw_specs.py", "    text = re.sub(r\"\\s+\", \" \", shown(text)).strip()\n",
          "    text = shown(text)\n")),
    ("#209: the changes older tickets left open are not named",
     edit("daw/scripts/daw_specs.py", "        if left:\n            rows.append(",
          "        if False:\n            rows.append(")),
    ("#209: a change the branch closed is named as left open",
     edit("daw/scripts/daw_specs.py", "            and name != own.rsplit(\"/\", 1)[-1]\n            and os.path.isdir(_full(root, \"/\".join(daw_change.CHANGES + (name,))))]\n",
          "            and name != own.rsplit(\"/\", 1)[-1]]\n")),
    ("#209: daw verify does not ask V7",
     edit("daw/scripts/daw_verify.py", "    _check_specs(run, root, ticket, state)\n    _check_journal",
          "    _check_journal")),
    ("#209: closing the ticket switches V7 off",
     edit("daw/scripts/daw_verify.py", "        state = daw_specs.carried(state)\n",
          "")),
    ("#209: a ticket with no `specs` is asked V7",
     edit("daw/scripts/daw_verify.py", "        if not daw_specs.applies(state):\n            return\n        rows",
          "        rows")),
    ("#209: a V7 that cannot run passes",
     edit("daw/scripts/daw_verify.py", "        run.add(\"V7-specs\", NO_VERDICT, ticket, \"the descriptions",
          "        run.add(\"V7-specs\", PASS, ticket, \"the descriptions")),
    ("#209: a receipt a newer one replaced fails V1",
     edit("daw/scripts/daw_verify.py", "    if computed.get(\"file\") == filename and _superseded(",
          "    if False and _superseded(")),
    ("#209: a receipt is superseded by one that is not there",
     edit("daw/scripts/daw_verify.py", "    if not newer or newer == name or not os.path.isfile(\n            os.path.join(daw_state.receipts_dir(root, ticket), newer)):\n",
          "    if not newer or newer == name:\n")),
    ("#209: a receipt is superseded by one the journal witnessed before it",
     edit("daw/scripts/daw_verify.py", "    return name in seen and seen[-1] == newer\n",
          "    return name in seen and newer in seen\n")),
    ("#209: a superseded receipt is asked whether it was spent",
     edit("daw/scripts/daw_verify.py", "% computed[\"name\"])\n        return None\n",
          "% computed[\"name\"])\n        return gate\n")),
    ("#209: an impact scan's receipt a newer one replaced fails V1",
     edit("daw/scripts/daw_verify.py", "    if _superseded(root, ticket, name, impact_scan.receipt_name(content)):\n",
          "    if False:\n")),
    ("#209: the receipts of daw test are not ones a gate reads",
     edit("daw/scripts/daw_verify.py", "        if JSON_RECEIPT.match(name):\n",
          "        if False:\n")),
    ("#209: a receipt of daw test the journal does not witness passes",
     edit("daw/scripts/daw_verify.py", "    if daw_tests.read_named(root, ticket, name) is None:\n        run.add(",
          "    if False:\n        run.add(")),
    # ── #210: each scenario a ticket writes names its test ──────────────────
    # One fault for each rule, killed by tests/test_specs_apply.py,
    # tests/test_openspec_seal.py, tests/test_specs_verify.py,
    # tests/test_specs_upgrade.py or tests/test_specs_merge.py.
    ("#210: the step does not look a scenario's test up",
     edit("daw/scripts/daw_specs.py",
          "    if missing:\n        raise SpecsRefused(\"%s. Write",
          "    if False:\n        raise SpecsRefused(\"%s. Write")),
    ("#210: the step says a test is missing and not which scenario's",
     edit("daw/scripts/daw_specs.py",
          "\"capability `%s`, scenario `%s`: its test `%s` does not exist\" % row\n",
          "\"capability `%s`: its test `%s` does not exist\" % (row[0], row[2])\n")),
    ("#210: the step looks up the test of a requirement the change removes",
     edit("daw/scripts/daw_specs.py",
          "        if req[\"delta\"] in (\"ADDED\", \"MODIFIED\"):\n            texts",
          "        if True:\n            texts")),
    ("#210: the step asks a ticket approved before for its tests",
     edit("daw/scripts/daw_specs.py",
          "    if _owes_tests(root, ticket, state):\n        _tested",
          "    if True:\n        _tested")),
    ("#210: a test behind a symlink is a test of this repository",
     edit("daw/scripts/daw_specs.py",
          "                _no_symlink(root, mark[\"file\"])\n",
          "")),
    ("#210: a TEST line that is not well formed is passed over by the step",
     edit("daw/scripts/daw_specs.py",
          "                out.append((capability, scenario, mark[\"text\"]))\n                continue\n",
          "                continue\n")),
    ("#210: a test whose name is only part of another exists",
     edit("daw/scripts/daw_tests.py",
          "    return bool(name) and re.search(\n        r\"(?<![\\w])%s(?![\\w])\" % re.escape(name), text) is not None\n",
          "    return bool(name) and name in text\n")),
    ("#210: a test with no name exists in any file",
     edit("daw/scripts/daw_tests.py",
          "    return bool(name) and re.search(\n",
          "    return re.search(\n")),
    ("#210: a pipe is opened to look for a test",
     edit("daw/scripts/daw_tests.py",
          "    if not os.path.isfile(full):\n        return False\n    try:\n",
          "    if not os.path.exists(full):\n        return False\n    try:\n")),
    ("#210: a TEST line names a file outside the repository",
     edit("daw/scripts/daw_change.py",
          "part in (\"\", \".\", \"..\") for part",
          "part == \"\" for part")),
    ("#210: a TEST line inside a code fence is one",
     edit("daw/scripts/daw_change.py",
          "        elif scenario is not None and not inside:\n",
          "        elif scenario is not None:\n")),
    ("#210: a TEST line outside a scenario is one",
     edit("daw/scripts/daw_change.py",
          "            requirement, scenario = kind == \"requirement\", None\n",
          "            requirement = kind == \"requirement\"\n")),
    ("#210: a TEST line under no requirement is left out of the define seal",
     edit("daw/scripts/daw_change.py",
          "            scenario = head if requirement else None\n",
          "            scenario = head\n")),
    ("#210: a TEST line is part of its scenario's sentence",
     edit("daw/scripts/daw_change.py",
          "                    if tests[i][\"file\"]:\n                        continue\n",
          "")),
    ("#210: a TEST line that is not well formed is left out of the define seal",
     edit("daw/scripts/daw_change.py",
          "for i, _, mark in test_lines(text) if mark[\"file\"]}",
          "for i, _, mark in test_lines(text)}")),
    ("#210: the TEST lines PLAN writes drop the approval of DEFINE",
     edit("daw/scripts/validate-transition.py",
          "_daw_module(\"daw_receipt\").change_defined(",
          "_daw_module(\"daw_receipt\").change_sealed(")),
    ("#210: DEFINE's receipt seals the TEST lines PLAN writes later",
     edit("daw/scripts/validate_prd.py",
          "daw_receipt.change_defined(root, change)",
          "daw_receipt.change_sealed(root, change)")),
    ("#210: the TEST lines PLAN writes drop what the change was approved against",
     edit("daw/scripts/daw_specs.py",
          "    return _digest(daw_receipt.change_defined(root, change))\n",
          "    return _digest(daw_receipt.change_sealed(root, change))\n")),
    ("#210: the define seal leaves TEST lines out of files nobody parses",
     edit("daw/scripts/daw_receipt.py",
          "        if (parts[0] == \"specs\" and parts[-1] == \"spec.md\"\n                and not any(p.startswith(\".\") for p in parts)):\n",
          "        if True:\n")),
    ("#210: a scenario with no TEST line passes",
     edit("daw/scripts/validate_spec.py",
          "                why = \"it has no TEST line\"\n",
          "                continue\n")),
    ("#210: a scenario with two TEST lines passes",
     edit("daw/scripts/validate_spec.py",
          "            elif len(marks) > 1:\n",
          "            elif False:\n")),
    ("#210: a TEST line that is not well formed passes the Spec",
     edit("daw/scripts/validate_spec.py",
          "            if why:\n                bad.append(",
          "            if why and (not marks or marks[0][\"file\"]):\n                bad.append(")),
    ("#210: a TEST line names a test the Spec does not require",
     edit("daw/scripts/validate_spec.py",
          "                if \"%s::%s\" % (file, name) not in whole and (file, name) not in bare:\n",
          "                if False:\n")),
    ("#210: a test of the same name in a file the block does not list is the Required one",
     edit("daw/scripts/validate_spec.py",
          "(file, name) not in bare:\n",
          "name not in {t for _, t in bare}:\n")),
    ("#210: a removed requirement owes a test",
     edit("daw/scripts/validate_spec.py",
          "                if req[\"delta\"] in (\"REMOVED\", \"RENAMED\"):\n",
          "                if False:\n")),
    ("#210: PLAN edits the change DEFINE approved",
     edit("daw/scripts/validate_spec.py",
          "    elif approved != now:\n        fail(",
          "    elif False:\n        fail(")),
    ("#210: a change no receipt of DEFINE names is taken as approved",
     edit("daw/scripts/validate_spec.py",
          "    if approved is None:\n        fail(\"F-SPEC-OS-03\",",
          "    if approved is None:\n        approved = now\n    elif False:\n        fail(\"F-SPEC-OS-03\",")),
    ("#210: validating the change again from PLAN approves an edit",
     edit("daw/scripts/daw_receipt.py",
          "    return approved if left else found\n",
          "    return found\n")),
    ("#210: a receipt of DEFINE written after its edge stands in for a missing one",
     edit("daw/scripts/daw_receipt.py",
          "    return approved if left else found\n",
          "    return approved or found\n")),
    ("#210: a Spec approved before is asked for its tests",
     edit("daw/scripts/validate_spec.py",
          "            if not is_fix and daw_receipt.approved_before_tests(\n",
          "            if False and daw_receipt.approved_before_tests(\n")),
    ("#210: a ticket whose state cannot be read is not asked for its tests",
     edit("daw/scripts/validate_spec.py",
          "            state = None\n            fail(\"F-SPEC-OS-03\", \"the state does not say",
          "            state = None\n            ok(\"F-SPEC-OS-03\", \"the state does not say")),
    ("#210: the Spec's receipt does not say how many scenarios name a test",
     edit("daw/scripts/daw_receipt.py",
          "    if tests is not None:\n        body += \"tests: %s\\n\" % tests\n",
          "")),
    ("#210: daw verify does not compare the tests a Spec's receipt counts",
     edit("daw/scripts/daw_verify.py",
          "    for key in (\"tier\", \"openspec\", \"facts\", \"tests\", \"depends\", \"levels\"):\n",
          "    for key in (\"tier\", \"openspec\", \"facts\", \"depends\", \"levels\"):\n")),
    # ── #211: a FIX and a QUICK-FIX say what they do to what is described ────
    # One fault for each rule, killed by tests/test_specs_fix.py,
    # tests/test_validators.py, tests/test_openspec_seal.py or
    # tests/test_specs_merge.py.
    ("#211: a document that says it twice is read once",
     edit("daw/scripts/daw_change.py",
          "    if len(said) > 1:\n        raise ChangeError(\"it has %d `**Desc",
          "    if False:\n        raise ChangeError(\"it has %d `**Desc")),
    ("#211: a line that says another thing reads as no line",
     edit("daw/scripts/daw_change.py",
          "    if not m:\n        raise ChangeError(\"its line is not",
          "    if not m:\n        return None\n        raise ChangeError(\"its line is not")),
    ("#211: the template's placeholder is a reason",
     edit("daw/scripts/daw_change.py",
          "    if not any(c.isalnum() for c in _PLACEHOLDER.sub(\"\", m.group(1))):\n",
          "    if not any(c.isalnum() for c in m.group(1)):\n")),
    ("#211: a line in an example is the document's",
     edit("daw/scripts/daw_change.py",
          "            if not inside and _DESCRIBED.match(ln)]\n",
          "            if _DESCRIBED.match(ln)]\n")),
    ("#211: the RCA's receipt does not seal its change",
     edit("daw/scripts/daw_receipt.py",
          "    return text if change is None else text + change_defined(root, change)\n",
          "    return text\n")),
    ("#211: a state nobody can read is a ticket that owes nothing",
     edit("daw/scripts/daw_specs.py",
          "    if state.get(\"phase\", \"?\") == \"?\":\n        raise",
          "    if state.get(\"phase\", \"?\") == \"?\":\n        return None\n        raise")),
    ("#211: a `specs` DAW never writes is a ticket classified before",
     edit("daw/scripts/daw_specs.py",
          "    if state.get(\"specs\") not in (None, DAW):\n",
          "    if False:\n")),
    ("#211: a QUICK-FIX has a change",
     edit("daw/scripts/daw_specs.py",
          "    if change is not None and tier != \"FIX\":\n",
          "    if False:\n")),
    ("#211: a FIX says the behaviour is unchanged and has a change that alters it",
     edit("daw/scripts/daw_specs.py",
          "    if change is not None and reason is not None:\n",
          "    if False:\n")),
    ("#211: a FIX says neither",
     edit("daw/scripts/daw_specs.py",
          "    if change is None and reason is None:\n",
          "    if False:\n")),
    ("#211: the line in the change's own proposal is not read",
     edit("daw/scripts/daw_specs.py",
          "        if change is not None and reason is None and tier == \"FIX\":\n",
          "        if False:\n")),
    ("#211: a fix closes over a description edited by hand",
     edit("daw/scripts/daw_specs.py",
          "    if edited:\n        raise",
          "    if False:\n        raise")),
    ("#211: a hand edit staged and put back on disk is not seen",
     edit("daw/scripts/daw_specs.py",
          "                or _in_index(root, rel) != left[cap]):\n",
          "                or False):\n")),
    ("#211: a new description nobody added to git is not seen",
     edit("daw/scripts/daw_specs.py",
          "    for args in (diff + (base,), diff + (\"--cached\", base),\n                 (\"ls-files\", \"--others\", \"--exclude-standard\", \"-z\")):\n",
          "    for args in (diff + (base,), diff + (\"--cached\", base)):\n")),
    ("#211: a description reached through a symlink is not seen",
     edit("daw/scripts/daw_specs.py",
          "    for rel in sorted(listed):\n        _no_symlink(root, rel)\n",
          "")),
    ("#211: what the ticket under a fix applied is an edit by hand",
     edit("daw/scripts/daw_specs.py",
          "    left, edited = _before(root, ticket, sorted(caps), base, check=True), []\n",
          "    left, edited = {c: _at_commit(root, base, description_path(c)) for c in caps}, []\n")),
    ("#211: what the fix's own change wrote is an edit by hand",
     edit("daw/scripts/daw_specs.py",
          "            if m and m.group(1) not in own}\n",
          "            if m}\n")),
    ("#211: a description in conflict is the one git had",
     edit("daw/scripts/daw_specs.py",
          "    if len(entries) > 1 or entries[0][2] != b\"0\":\n",
          "    if False:\n")),
    ("#211: the command that puts a staged description back leaves it staged",
     edit("daw/scripts/daw_specs.py",
          "(\"git rm -f --\" if _index_entries(root, [rel]) else \"rm\",",
          "(\"rm\",")),
    ("#211: the command that puts it back names an unquoted path",
     edit("daw/scripts/daw_specs.py",
          "                           shlex.quote(rel)) if text is None else\n",
          "                           rel) if text is None else\n")),
    ("#211: a finished run is undone to the witness the cut one left",
     edit("daw/scripts/daw_specs.py",
          "    if os.path.lexists(_receipt_path(root, ticket)):       # a cut run's, as in `run_step`\n",
          "    if False:\n")),
    ("#211: the receipt of a fix does not say why",
     edit("daw/scripts/daw_specs.py",
          "\"base\": base, \"specs\": {}, \"unchanged\": reason})",
          "\"base\": base, \"specs\": {}, \"unchanged\": None})")),
    ("#211: a FEATURE may have a receipt of no change",
     edit("daw/scripts/daw_specs.py",
          "    if not applies(state) or not may_leave(root, ticket, state, commits):\n",
          "    if False:\n")),
    ("#211: a receipt of no change names what it changed",
     edit("daw/scripts/daw_specs.py",
          "    if body[\"archived\"] or body[\"change_sha256\"] or body[\"specs\"]:\n",
          "    if False:\n")),
    ("#211: a receipt gives a reason the approved document does not",
     edit("daw/scripts/daw_specs.py",
          "    if body[\"unchanged\"] != _left_as_is(root, ticket, state, commits)[0]:\n",
          "    if False:\n")),
    ("#211: going back does not take the receipt of a fix back",
     edit("daw/scripts/daw_specs.py",
          "    if body is not None and not _malformed(body) and body[\"change\"] is None:\n",
          "    if False:\n")),
    ("#211: the approval of a fix with no change asks for one",
     edit("daw/scripts/daw_specs.py",
          "(_change_named(root, ticket) is None\n",
          "(False\n")),
    ("#211: daw specs apply asks a fix with no change for one",
     edit("daw/scripts/daw_specs.py",
          "        if may_leave(root, ticket, state):\n            done",
          "        if False:\n            done")),
    ("#211: a scenario a MODIFIED drops is not named",
     edit("daw/scripts/daw_specs.py",
          "                out.append((cap, name, scenario))\n",
          "                pass\n")),
    ("#211: a requirement renamed in the same change drops nothing",
     edit("daw/scripts/daw_specs.py",
          "        held = was.get((cap, name), name)\n",
          "        held = name\n")),
    ("#211: a REMOVED requirement drops its scenarios",
     edit("daw/scripts/daw_specs.py",
          "        if req[\"delta\"] != \"MODIFIED\":\n            continue\n        cap",
          "        if False:\n            continue\n        cap")),
    ("#211: the trial in DEFINE does not apply the change",
     edit("daw/scripts/daw_specs.py",
          "    apply_change(before, parsed)\n    return _dropped",
          "    return _dropped")),
    ("#211: a change that does not apply passes DEFINE",
     edit("daw/scripts/validate_prd.py",
          "        fail(\"F-PRD-13\", \"the change does not apply",
          "        ok(\"F-PRD-13\", \"the change does not apply")),
    ("#211: a base git cannot say passes for a change that applies",
     edit("daw/scripts/validate_prd.py",
          "        warn(\"F-PRD-13\", \"whether",
          "        ok(\"F-PRD-13\", \"whether")),
    ("#211: the change is tried again once the ticket left DEFINE",
     edit("daw/scripts/validate_prd.py",
          "    if state.get(\"phase\") != \"DEFINE\":\n",
          "    if False:\n")),
    ("#211: a FEATURE's change is not tried in DEFINE",
     edit("daw/scripts/validate_prd.py",
          "            ok(\"F-PRD-14\", \"the change says what it alters of what is described\")\n        _trial(root, ticket, state, fail, ok, warn, rows)\n",
          "            ok(\"F-PRD-14\", \"the change says what it alters of what is described\")\n")),
    ("#211: F-PRD-14 is not asked of a fix",
     edit("daw/scripts/validate_prd.py",
          "    if fix:\n        change, sealed =",
          "    if False:\n        change, sealed =")),
    ("#211: a state that cannot be read passes F-PRD-14",
     edit("daw/scripts/validate_prd.py",
          "        fail(\"F-PRD-14\", \"what the ticket owes of",
          "        str(\"what the ticket owes of")),
    ("#211: a FEATURE says the behaviour is unchanged beside its requirements",
     edit("daw/scripts/validate_prd.py",
          "        if said:\n            fail(\"F-PRD-14\"",
          "        if False:\n            fail(\"F-PRD-14\"")),
    ("#211: the change of a FIX is not judged with its RCA",
     edit("daw/scripts/validate_prd.py",
          "    _judge_change(parsed, \"FIX\", of_the_change(fail), of_the_change(ok), of_the_change(warn), [],\n"
          "                  root, ticket, _part_row(root, ticket, fail, warn))\n",
          "")),
    ("#211: a fix is asked to invent an NFR",
     edit("daw/scripts/validate_prd.py",
          " and not (p == \"NFR\" and tier == \"FIX\")]\n",
          "]\n")),
    ("#211: a FIX's change earns a receipt apart from its RCA",
     edit("daw/scripts/validate_prd.py",
          "    if state and daw_specs.is_fix(state.get(\"tier\")):\n",
          "    if False:\n")),
    ("#211: an RCA that names itself a split index skips F-PRD-14",
     edit("daw/scripts/validate_prd.py",
          "    if SPLIT_INDEX.search(text) and not fix:\n",
          "    if SPLIT_INDEX.search(text):\n")),
    ("#211: an RCA that names itself a multirepo index skips F-PRD-14",
     edit("daw/scripts/validate_prd.py",
          "            and not fix):\n",
          "            ):\n")),
    ("#211: the receipt of an RCA does not name the change it seals",
     edit("daw/scripts/validate_prd.py",
          "sealed, args.tier, openspec=change))\n        if change:",
          "sealed, args.tier))\n        if change:")),
    ("#211: the status box does not say why the descriptions stay",
     edit("daw/scripts/transition.py",
          "    if why:\n        lines.append(\"   described",
          "    if False:\n        lines.append(\"   described")),
    ("#211: a FIX leaves CLASSIFY without `specs`",
     edit("daw/scripts/validate-transition.py",
          "SPECS_TIERS = (\"FEATURE\", \"FIX\", \"QUICK-FIX\")\n",
          "SPECS_TIERS = (\"FEATURE\",)\n")),
    ("#211: the define gate of a FIX does not see its change edited",
     edit("daw/scripts/validate-transition.py",
          "sealer=_fix_sealer(state.get(\"ticket\")) if new_fix else None)",
          "sealer=None)")),
    ("#211: a FIX classified before is asked for a receipt over its change",
     edit("daw/scripts/validate-transition.py",
          "sealer=_fix_sealer(state.get(\"ticket\")) if new_fix else None)",
          "sealer=_fix_sealer(state.get(\"ticket\")))")),
    ("#211: a change opens the define gate of a QUICK-FIX",
     edit("daw/scripts/validate-transition.py",
          "    if new_fix and rules == \"QUICK-FIX\":\n",
          "    if False:\n")),
    ("#211: the fix-plan of a FIX with a change may not name it",
     edit("daw/scripts/validate_spec.py",
          "                fix_change = daw_change.find_change(repo, ticket)\n",
          "                pass\n")),
    ("#211: a fix-plan of two changes passes as one with none",
     edit("daw/scripts/validate_spec.py",
          "            fail(\"F-SPEC-OS-01\", \"whether the FIX has",
          "            ok(\"F-SPEC-OS-01\", \"whether the FIX has")),
    ("#211: the tests a fix-plan names are not read",
     edit("daw/scripts/validate_spec.py",
          "    if is_fix:\n        blocks.append(",
          "    if False:\n        blocks.append(")),
    ("#211: a fix-plan approved before the FIX had a change spares its tests",
     edit("daw/scripts/validate_spec.py",
          "            if not is_fix and daw_receipt.approved_before_tests(\n",
          "            if daw_receipt.approved_before_tests(\n")),
    ("#211: the step does not look up the tests of a FIX whose fix-plan was approved before it had a change",
     edit("daw/scripts/daw_specs.py",
          "    return is_fix(state.get(\"tier\")) or not daw_receipt.approved_before_tests(\n",
          "    return not daw_receipt.approved_before_tests(\n")),
    ("#211: PLAN edits the RCA DEFINE approved with its change",
     edit("daw/scripts/validate_spec.py",
          "    elif approved != now:\n        fail(",
          "    elif approved != now and not is_fix:\n        fail(")),
    ("#211: a FIX owes the tests of a change that is not its own",
     edit("daw/scripts/validate_spec.py",
          " and (not is_fix or change == fix_change):\n",
          ":\n")),
    # ── #212: a described test stays, and CI proves the descriptions ────────
    # One fault for each rule. The described test: tests/test_specs_merge.py.
    ("#212: a described test the branch removed passes",
     edit("daw/scripts/daw_specs.py",
          "    _removed_tests(root, ticket, state, parsed if body is not None else None, texts, base, fail)\n",
          "")),
    ("#212: a test the merge base had lost already fails the branch",
     edit("daw/scripts/daw_specs.py",
          "            elif test not in was:\n",
          "            else:\n")),
    ("#212: a test the ticket under this one brought may go",
     edit("daw/scripts/daw_specs.py",
          "for other, parsed in _stacked(root, ticket, [capability], base)]\n    if applied",
          "for other, parsed in ()]\n    if applied")),
    ("#212: a test the ticket's own change brought may go after the step",
     edit("daw/scripts/daw_specs.py",
          "    if applied is not None:\n",
          "    if False:\n")),
    ("#212: a test the ticket has still to write fails before CLOSEOUT",
     edit("daw/scripts/daw_specs.py",
          "parsed if body is not None else None, texts",
          "parsed, texts")),
    ("#212: a requirement the change removes owes its test until CLOSEOUT",
     edit("daw/scripts/daw_specs.py",
          "    if body is None and own and want.keys() >= set(own):\n",
          "    if False:\n")),
    ("#212: a change that does not apply lets every test go",
     edit("daw/scripts/daw_specs.py",
          "            pass                         # it says nothing",
          "            want = {}                    # it says nothing")),
    ("#212: only the descriptions the ticket touches are asked for their tests",
     edit("daw/scripts/daw_specs.py",
          "    for capability in _described_at(root, base).difference(own, changed):\n",
          "    for capability in ():\n")),
    ("#212: a capability in conflict is asked for its tests",
     edit("daw/scripts/daw_specs.py",
          ".difference(own, changed):\n",
          ".difference():\n")),
    ("#212: a capability in conflict before CLOSEOUT stops V7",
     edit("daw/scripts/daw_specs.py",
          "    if body is None and own and want.keys() >= set(own):\n",
          "    if body is None and own:\n")),
    ("#212: a TEST line taken out by hand takes its test with it",
     edit("daw/scripts/daw_specs.py",
          "    for capability, text in sorted(texts.items()):\n        rel, gone",
          "    for capability in sorted(texts):\n        text = (_bytes(_full(root, description_path(capability))) or b\"\").decode(\"utf-8\", \"replace\")\n        rel, gone")),
    ("#212: a Spec approved before #210 owes the tests its change brought",
     edit("daw/scripts/daw_specs.py",
          " if _owes_tests(root, who, held)\n",
          "\n")),
    ("#212: the Spec of the ticket under this one is looked for among this one's receipts",
     edit("daw/scripts/daw_specs.py",
          "        root, ticket, folder=daw_state.receipts_dir(root, ticket))\n",
          "        root, ticket)\n")),
    ("#212: a symlink at the merge base stops V7",
     edit("daw/scripts/daw_specs.py",
          "    except SpecsRefused:\n        return None\n    return None if data",
          "    except ZeroDivisionError:\n        return None\n    return None if data")),
    ("#212: a test file at the merge base that is no UTF-8 stops V7",
     edit("daw/scripts/daw_specs.py",
          "    return data.decode(\"utf-8\", \"replace\").replace(",
          "    return data.decode(\"utf-8\").replace(")),
    ("#212: a description with CRLF at the merge base names no test",
     edit("daw/scripts/daw_specs.py",
          "    return data.decode(\"utf-8\", \"replace\").replace(\"\\r\\n\", \"\\n\")\n",
          "    return data.decode(\"utf-8\", \"replace\")\n")),
    ("#212: a test git cannot read at the merge base was never there",
     edit("daw/scripts/daw_specs.py",
          "    except SpecsRefused:\n        return None\n    return None if data",
          "    except (SpecsRefused, SpecsUnknown):\n        return None\n    return None if data")),
    ("#212: the row names one removed test of several",
     edit("daw/scripts/daw_specs.py",
          "\"scenario `%s`: `%s`\" % item for item in gone))",
          "\"scenario `%s`: `%s`\" % item for item in gone[:1]))")),
    ("#212: the row does not say which scenario lost its test",
     edit("daw/scripts/daw_specs.py",
          "\"scenario `%s`: `%s`\" % item for item in gone))",
          "\"`%s`\" % item[1] for item in gone))")),
    # The pinned OpenSpec validator: tests/test_openspec_validator.py,
    # tests/test_pre_pr.py or tests/test_suite_split.py.
    ("#212: the OpenSpec check takes an example without the four operations",
     edit("scripts/check_openspec.py",
          "    if has != OPERATIONS:\n",
          "    if False:\n")),
    ("#212: a validator that had nothing to validate passes",
     edit("scripts/check_openspec.py",
          "    if sorted(i[:2] for i in items) != sorted(want):\n",
          "    if False:\n")),
    ("#212: a description the validator refuses passes",
     edit("scripts/check_openspec.py",
          "        elif valid is not True:\n",
          "        elif False:\n")),
    ("#212: a validator that refuses nothing passes",
     edit("scripts/check_openspec.py",
          "            if valid is not False:\n",
          "            if False:\n")),
    ("#212: the validator's exit is not read",
     edit("scripts/check_openspec.py",
          "    if not found and (code != 0) != bool(refused):\n",
          "    if False:\n")),
    ("#212: a validator that gives no result passes",
     edit("scripts/check_openspec.py",
          "        return [\"it gave no result",
          "        return [] and [\"it gave no result")),
    ("#212: the validator is given the descriptions before the change",
     edit("scripts/check_openspec.py",
          "    write(work, after)\n",
          "")),
    ("#212: a validator that could not be asked passes",
     edit("scripts/check_openspec.py",
          "file=sys.stderr)\n            return 2\n",
          "file=sys.stderr)\n            return 0\n")),
    ("#212: the validator is installed with its install scripts",
     edit("scripts/check_openspec.py",
          "\"--ignore-scripts\", ",
          "")),
    ("#212: the validator sees this process's environment",
     edit("scripts/check_openspec.py",
          "dict({k: os.environ[k] for k in KEPT if k in os.environ}, HOME",
          "dict(os.environ, HOME")),
    ("#212: the validator reports its use",
     edit("scripts/check_openspec.py",
          "QUIET = {\"DO_NOT_TRACK\": \"1\", ",
          "QUIET = {")),
    ("#212: a Node too old for the validator is not named",
     edit("scripts/check_openspec.py",
          "    if _numbers(has) < _numbers(needs):\n",
          "    if False:\n")),
    ("#212: a validator that hangs is waited for",
     edit("scripts/check_openspec.py",
          "timeout=seconds)",
          "timeout=None)")),
    ("#212: the validator is not pinned to one version",
     edit("scripts/openspec/package.json",
          "\"2.5.0\"",
          "\"^2.5.0\"")),
    ("#212: the required checks do not wait for the OpenSpec validator",
     edit(".github/workflows/verify.yml",
          "    needs: [plan, shard, prose, openspec]\n",
          "    needs: [plan, shard, prose]\n")),
    ("#212: the required checks do not read what the OpenSpec validator said",
     edit(".github/workflows/verify.yml",
          " && test \"$OPENSPEC\" = success\n",
          "\n")),
    ("#212: CI does not run the OpenSpec validator",
     edit(".github/workflows/verify.yml",
          "        run: python3 scripts/check_openspec.py\n",
          "        run: \"true\"\n")),
    ("#212: make pre-pr does not run the OpenSpec validator where npm is",
     edit("Makefile",
          "$(if $(strip $(NPM)),python3",
          "$(if ,python3")),
    ("#212: make pre-pr leaves the OpenSpec validator out and does not say so",
     edit("Makefile",
          "@echo \"openspec: skipped, there is no npm here; verify.yml runs it\"",
          "@true")),
    ("#212: a package under the validator has no hash",
     edit_re("scripts/openspec/package-lock.json", r"^ +\"integrity\": .*\n", "",
             "the first package's hash")),
    # #154: a ticket waits on another. One fault for each rule of
    # daw_blockers.py, of the forge's relation and of who calls it, killed by
    # tests/test_ticket_blockers*.py and tests/test_daw_list.py (RULES_154).
    ("#154 closed: a blocker still open on origin stops blocking once it merged",
     edit("daw/scripts/daw_blockers.py",
          "        if still:                             # open on origin: no merge is asked about\n",
          "        if False:\n")),
    ("#154 closed: a CLOSEOUT somebody still owns is closed",
     edit("daw/scripts/daw_blockers.py",
          '        if phase == "CLOSEOUT" and state.get("owner") is None:\n',
          '        if phase == "CLOSEOUT":\n')),
    ("#154 closed: a paused blocker is closed",
     edit("daw/scripts/daw_blockers.py",
          "        if phase == daw_state.IDLE and not _paused(state):\n",
          "        if phase == daw_state.IDLE:\n")),
    ("#154 closed: the first of several branches naming the blocker is read",
     edit("daw/scripts/daw_blockers.py",
          "        if len(found) > 1:\n",
          "        if False:\n")),
    ("#154 closed: a state that cannot be read is an open one",
     edit("daw/scripts/daw_blockers.py",
          "        if not isinstance(phase, str) or not phase:\n",
          "        if False:\n")),
    ("#154 merged: a closed blocker with nothing merged stops blocking",
     edit("daw/scripts/daw_blockers.py",
          '            return False, "no merged pull request names %s in %s" % (by, slug)\n',
          "            return True, None\n")),
    ("#154 merged: a row that says done stands in for the forge",
     edit("daw/scripts/daw_blockers.py",
          '            merged, why = self._merge(part.get("ticket", by), part["repo"])\n',
          '            merged, why = (True, None) if part["status"] == "done" else self._merge('
          'part.get("ticket", by), part["repo"])\n')),
    ("#154 merged: one part's merge is enough",
     edit("daw/scripts/daw_blockers.py",
          "        if still:\n"
          '            return _said(BLOCKED, "; ".join(still))\n'
          "        if unknown:\n",
          "        if len(still) == len(parts):\n"
          '            return _said(BLOCKED, "; ".join(still))\n'
          "        if unknown:\n")),
    ("#154 merged: a dropped part has to merge too",
     edit("daw/scripts/daw_blockers.py",
          'return [p for p in self.records[by]["parts"] if not daw_tickets.is_dropped(p)]',
          'return list(self.records[by]["parts"])')),
    ("#154 merged: an unsplit ticket's repository is never found on the forge",
     edit("daw/scripts/daw_blockers.py",
          '        slug = forge.slug_of(clone, why)\n',
          '        slug = None\n')),
    ("#154 registry: one that cannot be fetched holds no links",
     edit("daw/scripts/daw_blockers.py",
          '        except (daw_tickets.Failed, daw_tickets.Invalid, ask.CouldNotAsk) as why:\n'
          '            return _verdict(ticket, notes=[_said(\n'
          '                UNKNOWN,',
          '        except (daw_tickets.Failed, daw_tickets.Invalid, ask.CouldNotAsk) as why:\n'
          '            return _verdict(ticket, notes=[_said(\n'
          '                CLEAR,')),
    ("#154 registry: a repository with no origin that fetched one before has none",
     edit("daw/scripts/daw_blockers.py",
          '                or ask.commit(self.root, ref) is not None)\n',
          '                )\n')),
    ("#154 record: another write of the record loses its links",
     edit("daw/scripts/daw_tickets.py",
          '    if rec.get("blocked-by"):\n',
          "    if False:\n")),
    ("#154 record: a blocker named twice is taken",
     edit("daw/scripts/daw_tickets.py",
          "        if ticket in ids[:n]:\n",
          "        if False:\n")),
    ("#154 record: a blocker may be any text",
     edit("daw/scripts/daw_tickets.py",
          "        m = _ID.match(ticket)\n"
          "        if not m or int(m.group(2)) == 0:\n"
          '            raise Invalid("%s: `Blocked by` is',
          "        m = _ID.match(ticket)\n"
          "        if False:\n"
          '            raise Invalid("%s: `Blocked by` is')),
    ("#154 person: a run writes what its ticket waits on",
     edit("daw/scripts/daw_blockers.py",
          "    if daw_state.run_scope(env):\n",
          "    if False:\n")),
    ("#154 person: the agent's shell unblocks its own ticket",
     edit("daw/scripts/hook-gate.py",
          '    return bool(_UNBLOCK_RUN.search(command or ""))',
          "    return False")),
    ("#154 person: an import of daw_blockers' unblock slips past the hook",
     edit("daw/scripts/hook-gate.py",
          '|\\bunblock\\s*\\(|\\bimport\\b[^\\n|;&]*\\bunblock\\b")',
          '")')),
    ("#154 source: under issue the record's field is ignored in silence",
     edit("daw/scripts/daw_blockers.py",
          '        stray = rec.get("blocked-by")\n',
          "        stray = None\n")),
    ("#154 source: under issue the forge's relation is never asked",
     edit("daw/scripts/daw_blockers.py",
          '        if source == "issue":\n',
          "        if False:\n")),
    ("#154 source: under counter the forge's relation is asked",
     edit("daw/scripts/daw_blockers.py",
          '        if source == "issue":\n',
          '        if rec.get("issue"):\n')),
    ("#154 source: under issue daw block writes the record",
     edit("daw/scripts/daw_blockers.py",
          '    if daw_tickets.id_source(root) == "issue":\n'
          "        daw_tickets.fetch(root)\n",
          "    if False:\n"
          "        daw_tickets.fetch(root)\n")),
    ("#154 source: daw block reads the settings of the folder it is called from",
     edit("daw/scripts/daw_blockers.py",
          "        daw_state.find_root() or os.path.abspath(\".\"))\n",
          "        os.path.abspath(\".\"))\n")),
    ("#154 source: a family's issues are asked in the member",
     edit("daw/scripts/daw_blockers.py",
          "        return self.root if self.own else daw_tickets.issue_home(self.root)\n",
          "        return self.root\n")),
    ("#154 source: daw list --repos asks an entry's workspace for its issues",
     edit("daw/scripts/daw_blockers.py",
          "        return self.root if self.own else daw_tickets.issue_home(self.root)\n",
          "        return daw_tickets.issue_home(self.root)\n")),
    ("#154 forge: an issue of another repository is read as this one's",
     edit("daw/scripts/forge.py",
          '            "elsewhere": raw["html_url"].rsplit("/", 1)[0].lower() != own.rsplit("/", 1)[0].lower()}\n',
          '            "elsewhere": False}\n')),
    ("#154 forge: a blocking issue with no ticket is ignored",
     edit("daw/scripts/daw_blockers.py",
          '            return _said(REFUSED, "its issue is blocked by %s, which has no ticket',
          '            return _said(CLEAR, "its issue is blocked by %s, which has no ticket')),
    ("#154 forge: a full page is the whole relation",
     edit("daw/scripts/forge.py",
          "    if len(issues) >= RELATION_PAGE:\n",
          "    if False:\n")),
    ("#154 forge: an issue of another shape is left out of the relation",
     edit("daw/scripts/forge.py",
          "    if any(i is None for i in issues):\n",
          "    issues = [i for i in issues if i]\n"
          "    if False:\n")),
    ("#154 forge: an issue closed as not planned is closed work",
     edit("daw/scripts/forge.py",
          '    dropped = raw["state"] == "closed" and raw.get("state_reason") == "not_planned"\n',
          "    dropped = False\n")),
    ("#154 forge: Azure DevOps' successor blocks its predecessor",
     edit("daw/scripts/forge.py",
          'link.get("rel") != _AZ_PREDECESSOR:\n',
          '"Dependency" not in str(link.get("rel")):\n')),
    ("#154 forge: a work item in a state DAW does not know is closed",
     edit("daw/scripts/forge.py",
          '"dropped" if low == _AZ_REMOVED else "open"), None\n',
          '"dropped" if low == _AZ_REMOVED else "closed"), None\n')),
    ("#154 forge: a removed work item is only an open one",
     edit("daw/scripts/forge.py",
          '_AZ_REMOVED = "removed"\n',
          '_AZ_REMOVED = "no such state"\n')),
    ("#154 forge: a work item of another shape has no predecessors",
     edit("daw/scripts/forge.py",
          "    if not ok:\n"
          '        return None, "az answered with something that is not work item %s." % number\n'
          "    low = state.strip().lower()\n",
          "    before, state = (before, state) if ok else ([], str(state))\n"
          "    low = state.strip().lower()\n")),
    ("#154 refused: a ticket may wait on itself",
     edit("daw/scripts/daw_blockers.py",
          "        if by == ticket:\n",
          "        if False:\n")),
    ("#154 refused: a blocker with no record may be written",
     edit("daw/scripts/daw_blockers.py",
          "        if by not in self.records:\n",
          "        if False:\n")),
    ("#154 refused: a blocker whose record is broken is one with no record",
     edit("daw/scripts/daw_blockers.py",
          "        if by in self.broken:\n",
          "        if False:\n")),
    ("#154 refused: the walk asks what blocks a ticket whose record is broken",
     edit("daw/scripts/daw_blockers.py",
          "        return [by for by in found if by in self.records and by != ticket]\n",
          "        return [by for by in found if by and by != ticket]\n")),
    ("#154 refused: a cycle is written",
     edit("daw/scripts/daw_blockers.py",
          "    cycle = asker.cycle(ticket)\n",
          "    cycle = None\n")),
    ("#154 refused: a cycle in the records is read as a wait",
     edit("daw/scripts/daw_blockers.py",
          "        cycle = self.cycle(ticket)\n",
          "        cycle = None\n")),
    ("#154 refused: a link is judged before the race and not after it",
     edit("daw/scripts/daw_blockers.py",
          "        _judge_link(root, ticket, by, new)\n"
          "        return new\n",
          '        if not wrote.get("judged"):\n'
          "            _judge_link(root, ticket, by, new)\n"
          '        wrote["judged"] = True\n'
          "        return new\n")),
    ("#154 refused: a cycle on the forge is read as a wait",
     edit("daw/scripts/daw_blockers.py",
          "        if cycle:\n"
          "            first = next(",
          "        if False:\n"
          "            first = next(")),
    ("#154 refused: the walk goes on through closed issues",
     edit("daw/scripts/daw_blockers.py",
          'for link in links or [] if link["state"] == "open"]\n',
          "for link in links or []]\n")),
    ("#154 order: a wait hides what is refused",
     edit("daw/scripts/daw_blockers.py",
          "_ORDER = (REFUSED, BLOCKED, UNKNOWN)\n",
          "_ORDER = (BLOCKED, REFUSED, UNKNOWN)\n")),
    ("#154 order: what is not known hides a wait",
     edit("daw/scripts/daw_blockers.py",
          "_ORDER = (REFUSED, BLOCKED, UNKNOWN)\n",
          "_ORDER = (REFUSED, UNKNOWN, BLOCKED)\n")),
    ("#154 unknown: a relation the forge cannot give is no relation",
     edit("daw/scripts/daw_blockers.py",
          'UNKNOWN, "the forge could not say what blocks its issue',
          'CLEAR, "the forge could not say what blocks its issue')),
    ("#154 unknown: a merge the forge cannot confirm is a merge",
     edit("daw/scripts/daw_blockers.py",
          '            return None, ("whether a pull request naming',
          '            return True, ("whether a pull request naming')),
    ("#154 unknown: an error nobody expected clears the ticket",
     edit("daw/scripts/daw_blockers.py",
          'notes=[_said(UNKNOWN, "what blocks it could not be read "',
          'notes=[_said(CLEAR, "what blocks it could not be read "')),
    ("#154 unknown: a forge that is down is waited for once per question",
     edit("daw/scripts/daw_blockers.py",
          "            self._down = why\n",
          "            pass\n")),
    ("#154 unknown: where the links are is read again for every ticket",
     edit("daw/scripts/daw_blockers.py",
          "        if self._source is None:\n",
          "        if True:\n")),
    ("#154 unknown: a repository the forge does not find is the forge down",
     edit("daw/scripts/daw_blockers.py",
          "        if not _ONE.search(why):\n",
          "        if True:\n")),
    ("#154 unknown: the forge's words reach the terminal as they came",
     edit("daw/scripts/daw_blockers.py",
          '    return daw_lease._clean("" if text is None else text, _OUTSIDE)\n',
          "    return str(text)\n")),
    ("#154 unknown: the relation is asked in the process's own environment",
     edit("daw/scripts/daw_blockers.py",
          'self.records[ticket].get("issue"), env=self.env,\n',
          'self.records[ticket].get("issue"), env=None,\n')),
    ("#154 unknown: the merge is asked in the process's own environment",
     edit("daw/scripts/daw_blockers.py",
          "            with forge._using(self.env):\n",
          "            with forge._using(None):\n")),
    ("#154 run: daw run starts a ticket that waits",
     edit("daw/scripts/daw_run.py",
          '    if waits["state"] != daw_blockers.CLEAR:\n',
          "    if False:\n")),
    ("#154 run: daw run starts a ticket nobody could judge",
     edit("daw/scripts/daw_run.py",
          '    if waits["state"] != daw_blockers.CLEAR:\n',
          '    if waits["state"] == daw_blockers.BLOCKED:\n')),
    ("#154 list: a dropped blocker unblocks in silence",
     edit("daw/scripts/daw_blockers.py",
          '        return _said(DROPPED, "%s was dropped',
          '        return _said(CLEAR, "%s was dropped')),
    ("#154 list: a dropped blocker is shown as any other",
     edit("daw/scripts/daw_list.py",
          '        if b["state"] == daw_blockers.DROPPED:\n',
          "        if False:\n")),
    ("#154 list: a finished ticket is asked about",
     edit("daw/scripts/daw_list.py",
          '        if all(p["status"] == "done" or daw_tickets.is_dropped(p) for p in parts):\n',
          "        if False:\n")),
    ("#154 list: --blocked filters nothing",
     edit("daw/scripts/daw_list.py",
          "        if blocked and not _still(row):\n",
          "        if False:\n")),
    ("#154 list: --blocked-by keeps a ticket whose wait is over",
     edit("daw/scripts/daw_list.py",
          'b["id"].lower() for b in _still(row) if b["id"]}',
          'b["id"].lower() for b in row["blocked_by"] if b["id"]}')),
    ("#154 list: a cycle is not shown",
     edit("daw/scripts/daw_list.py",
          'verdict["blockers"] + [\n'
          '            dict(note, id=None, remove=None) for note in verdict["notes"]]\n',
          'verdict["blockers"]\n')),
    ("#154 move: a transition does not ask what the ticket waits on",
     edit("daw/scripts/transition.py",
          '    if (args.write and _kind != "legacy"\n',
          '    if (False and _kind != "legacy"\n')),
    ("#154 move: a run is only warned",
     edit("daw/scripts/transition.py",
          "    return not unattended\n",
          "    return True\n")),
    ("#154 move: a session is refused",
     edit("daw/scripts/transition.py",
          "    return not unattended\n",
          "    return False\n")),
    ("#154 move: a session goes on with no warning",
     edit("daw/scripts/transition.py",
          "    for line in daw_blockers.lines(verdict):\n",
          "    for line in daw_blockers.lines(verdict) if unattended else []:\n")),
    ("#154 move: a preview asks the forge",
     edit("daw/scripts/transition.py",
          '    if (args.write and _kind != "legacy"\n',
          '    if (_kind != "legacy"\n')),
    ("#154 move: a refused resume leaves the checkout on the ticket's branch",
     edit("daw/scripts/transition.py",
          '        _RESUMED.append((root, left))\n',
          '        _RESUMED.append((root, None))\n')),
    # ── #233: a fault is judged by what is known to catch it ─────────────────
    #
    # tests/test_fault_catchers.py, test_fault_select.py, test_shard_plan.py,
    # test_mutations_workflow.py and test_check_ledger.py; each one's line is in
    # scripts/catchers.d/233.txt.
    ("#233: every fault pays for the whole suite again, whatever its lines say",
     edit("scripts/mutate.py",
          '        red, green, hung = ask(repo, asked)\n',
          '        red, green, hung = [], [], None\n', last=True)),
    ("#233: a check counts as red because another check of its unit is",
     edit("scripts/mutate.py",
          '            hit = any(lines.says(c.what, r, c.unit, _suite_text()) for r in printed[c.unit])',
          '            hit = bool(printed[c.unit])', last=True)),
    ("#233: the unit of a catcher stops at another check's red",
     edit("scripts/mutate.py",
          '    env = {k: v for k, v in os.environ.items() if k != "DAW_STOP_ON_FIRST_FAILURE"}',
          '    env = dict(os.environ)', last=True)),
    ("#233: a shared helper going red for any label is the one a line names",
     edit("scripts/catchers.py",
          '        return first == text\n',
          '        return first == text or satisfies(text, first)\n')),
    ("#233: --unit runs every unit of the suite",
     edit("scripts/verify_install.sh",
          '  RUN_UNITS="$ONLY_UNIT"   #',
          '  RUN_UNITS="$UNIT_IDS"   #')),
    ("#233: a fault its catchers miss survives without the whole suite being asked",
     edit("scripts/mutate.py",
          '        caught, found = ask_whole_suite(repo)\n',
          '        caught, found = False, None\n', last=True)),
    ("#233: a line that does not work alone is proposed all the same",
     edit("scripts/mutate.py",
          '        if found is not None and not ask(repo, [found])[0]:',
          '        if False:', last=True)),
    ("#233: a test is red in every mutated copy, for the anchor the fault itself replaced",
     edit("tests/fault_kit.py",
          '    if not os.path.exists(os.path.join(str(root), ".git")):\n        return False\n', '')),
    ("#233: a fault that survived leaves the run green",
     edit("scripts/mutate.py",
          '    return 1 if (survived or broken) else 0\n',
          '    return 1 if broken else 0\n', last=True)),
    ("#233: a catcher that is red with no fault injected is believed",
     edit("scripts/mutate.py",
          '    refused = catchers_baseline(asked)\n',
          '    refused = []\n', last=True)),
    ("#233: a test that is skipped passes for a catcher that is green",
     edit("scripts/mutate.py",
          'if about(c, ("FAILED", "ERROR")) or not about(c, ("PASSED",))]',
          'if about(c, ("FAILED", "ERROR"))]', last=True)),
    ("#233: a fault a change adds needs no line",
     edit("scripts/mutate.py",
          '            if label not in before and not lines.get(label)]',
          '            if False]', last=True)),
    ("#233: a fault the base already had with no line is asked for one",
     edit("scripts/mutate.py",
          '            if label not in before and not lines.get(label)]',
          '            if not lines.get(label)]', last=True)),
    ("#233: a line may name a fault the list does not have",
     edit("scripts/catchers.py",
          '        if label not in labels:\n',
          '        if False:\n')),
    ("#233: a line may name a test the tree does not have",
     edit("scripts/catchers.py",
          '        if not re.search(r"^\\s*(?:async\\s+)?%s %s\\b" % (word, name), text, re.M):',
          '        if False:')),
    ("#233: two faults may share a description, and a line could mean either",
     edit("scripts/mutate.py",
          '        if label in said:\n',
          '        if False:\n', last=True)),
    ("#233: a touched file selects none of the faults that break it",
     edit("scripts/mutate.py",
          '                or files is None or files & touched\n',
          '                or files is None\n', last=True)),
    ("#233: a line the change alters does not select its fault",
     edit("scripts/mutate.py",
          '                or written_now.get(label) != written_then.get(label)\n', '', last=True)),
    ("#233: a touched test file selects none of the faults it catches",
     edit("scripts/mutate.py",
          '                or any(k[1] in (touched if k[0] == "test" else moved)',
          '                or any(k[1] in (() if k[0] == "test" else moved)', last=True)),
    ("#233: a touched unit selects none of the faults it catches",
     edit("scripts/mutate.py",
          '                or any(k[1] in (touched if k[0] == "test" else moved)',
          '                or any(k[1] in (touched if k[0] == "test" else ())', last=True)),
    ("#233: the code every unit of the suite shares is no unit's",
     edit("scripts/mutate.py",
          '    moved = set(units_now) | _pinned_units() if None in moved else moved\n',
          '', last=True)),
    ("#233: a fault the change adds or alters is not selected",
     edit("scripts/mutate.py",
          '        if (entries_now.get(label) != entries_then.get(label)\n',
          '        if (False\n', last=True)),
    ("#233: adding a fault selects every one that breaks mutate.py",
     edit("scripts/mutate.py",
          '        touched.discard("scripts/mutate.py")\n',
          '        pass\n', last=True)),
    ("#233: a change to the reader of the lines is not one to how a fault is judged",
     edit("scripts/mutate.py",
          '    return out, sorted((n, ast.dump(t)) for n, t in _names(catchers_text or "").items())',
          '    return out, []', last=True)),
    ("#233: a push to main starts the whole list again",
     edit(".github/workflows/mutations.yml",
          '  pull_request:\n  schedule:\n',
          '  pull_request:\n  push:\n    branches: [main]\n  schedule:\n')),
    ("#233: the weekly run measures nothing",
     edit(".github/workflows/mutations.yml",
          '          faults=all\n',
          '          faults=\n')),
    ("#233: a check no line names and the ledger does not carry is not said",
     edit("scripts/kill_map_ledger.py",
          '[keyed[k] for k in set(keyed) - caught - set(ledger)]',
          '[]')),
    ("#233: a check a line names may stay in the ledger",
     edit("scripts/kill_map_ledger.py",
          '         set(ledger) & caught, "A fault',
          '         set(), "A fault')),
    ("#233: a job runs the whole list again to compare the ledger",
     edit(".github/workflows/mutations.yml",
          '      - run: python3 scripts/kill_map_ledger.py --ledger docs/CHECKS-THAT-CANNOT-FAIL.md\n',
          '      - run: python3 scripts/mutate.py --shard 1/1 --faults all\n'
          '      - run: python3 scripts/kill_map_ledger.py --ledger docs/CHECKS-THAT-CANNOT-FAIL.md\n')),
    ("#233: the coverage waits for the runs of tests/ under load",
     edit(".github/workflows/mutations.yml",
          '    needs: [plan, mutations, anchors]\n',
          '    needs: [plan, mutations, anchors, load]\n')),
    ("#233: a catcher that hangs is waited for until the job is cancelled",
     edit("scripts/mutate.py",
          'p.communicate(timeout=ANSWER_LIMIT_MINUTES * 60)',
          'p.communicate()', last=True)),
    ("#233: a catcher that hangs undoes the red another one had already given",
     edit("scripts/mutate.py",
          '        except NoAnswer as exc:\n            return red, green, exc\n',
          '        except NoAnswer:\n            raise\n', last=True)),
    ("#233: the artifact actions of the mutations are named by a tag that can move",
     edit(".github/workflows/mutations.yml",
          'actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2',
          'actions/download-artifact@v8')),
    ("#233: a shard may slice another list than the plan's",
     edit("scripts/mutate.py",
          '        if not re.fullmatch(r"\\$\\{\\{\\s*needs\\.%s\\.outputs\\.faults\\s*\\}\\}" % re.escape(src), env):',
          '        if False:', last=True)),
    ("#233: the faults of one catcher are scattered over the shards",
     edit("scripts/mutate.py",
          '    known = sorted((f for f in faults if lines_of(f)), key=lambda f: (_keys(lines_of(f)), f))',
          '    known = sorted(f for f in faults if lines_of(f))', last=True)),
    ("#233: a plan of more jobs than GitHub starts is handed to it",
     edit("scripts/mutate.py",
          '        if len(shards) <= MAX_SHARDS:\n',
          '        if True:\n', last=True)),
    # ── The checks no fault provoked (#233) ─────────────────────────────────
    # The ledger asks every check of the suite for a fault, and these had none
    # of today's list. Most ask that the LEGAL path stays open, which no fault
    # tried: every one of the list opened a door, and none shut one.
    ("an agent's frontmatter is no longer YAML, so whatever reads it drops the agent",
     edit("agents/daw-arch-auditor.md",
          'model: inherit\n', 'model: inherit: always\n')),
    ("the installer calls a command that is not there, and installs all the same",
     edit("install.sh",
          'TARGETS="${TARGETS% }"\n',
          'TARGETS="${TARGETS% }"\ndaw_announce_targets || true\n')),
    ("the graph gives IDLE no way out, so no ticket can start",
     edit("daw/rules/transition-graph.json",
          '    "IDLE->CLASSIFY": {\n', '    "IDLE->START": {\n')),
    ("a declared abandon or pause stops being a way out of a ticket",
     edit("daw/scripts/validate-transition.py",
          '    return first in ("abandon", "abandoned", "pause", "paused")\n',
          '    return False\n')),
    ("the source guard refuses CODE too, the phase that writes source",
     edit("daw/scripts/validate-transition.py",
          '    if phase not in NO_SOURCE_PHASES:\n        return None\n\n    if _outside_repo',
          '    if _outside_repo')),
    ("a phase that writes no source may not write its own documents either",
     edit("daw/scripts/validate-transition.py",
          'ALLOWED_DIR_PREFIXES = ("docs/", "openspec/")', 'ALLOWED_DIR_PREFIXES = ()')),
    ("the seal over DAW's machinery takes in the directory a pause is written to",
     edit("daw/scripts/validate-transition.py",
          'PROTECTED_PREFIXES = (".daw/", ".daw-sessions/")',
          'PROTECTED_PREFIXES = (".daw/", ".daw-sessions/", ".daw-paused/")')),
    ("the post net replays a run from the phase it is in, and calls every legal one illegal",
     edit("daw/scripts/validate-transition.py",
          '    prior = {"phase": IDLE, "tier": tier, "gates": {}, "history": history[:start]}\n',
          '    prior = {"phase": disk_state.get("phase", IDLE), "tier": tier, "gates": {},\n'
          '             "history": history[:start]}\n')),
    ("the post hook reports a forged state where it could refuse it",
     edit("daw/scripts/hook-gate.py",
          '        _refuse = report_post if args.dialect in POST_CANNOT_BLOCK else deny\n',
          '        _refuse = report_post\n')),
    ("Copilot's post hook says its finding where Copilot does not listen",
     edit("daw/scripts/hook-gate.py",
          '    if dialect == "copilot":\n'
          '        print(json.dumps({"additionalContext": "DAW: " + reason}))\n', '')),
    ("an upgrade writes over a skill the user edited",
     edit("scripts/install_target.py", '    if manifest.get(rel) == _fingerprint(dst_path):\n', '    if manifest.get(rel):\n')),
    ("the refusal at a gate stops naming the validation receipt it wants",
     edit("daw/scripts/validate-transition.py",
          '    return ("the %s gate needs a validation receipt for %s and there is none for its "\n',
          '    return ("the %s gate is not open for %s: nothing vouches for its "\n')),
    ("a fix-plan that says its order is refused as one that does not",
     edit("daw/scripts/validate_spec.py",
          '    elif _section_body(text, ("dependencies", "dependencias")):\n',
          '    elif not is_fix and _section_body(text, ("dependencies", "dependencias")):\n')),
    ("a commit takes its message from no file at all, the shown one included",
     edit("daw/scripts/hook-gate.py",
          '    if not re.search(r"(?:^|\\s)(?:-F|--file)[=\\s]+\\S*\\.daw-work/commit-message\\.txt", command):\n',
          '    if True:\n')),
    ("the review gate looks for a verdict under a name nobody is told to write",
     edit("daw/scripts/validate-transition.py",
          '    if "verifier:" in low and "arch:" in low:\n',
          '    if "verifier:" in low and "architect:" in low:\n')),
    ("a merge the forge confirms stops opening the family's row",
     edit("daw/scripts/validate-transition.py",
          '        if merged is True:\n            continue\n', '')),
    ("a row declared done with its reason is asked of the forge all the same",
     edit("daw/scripts/validate-transition.py",
          '        if not row["done"] or row["unverified_reason"]:\n',
          '        if not row["done"]:\n')),
    ("the session boot writes the state of a repository where nothing has started",
     edit("daw/scripts/session-boot.py",
          '    if not os.path.exists(path):\n        return "IDLE"\n',
          '    if not os.path.exists(path):\n'
          '        open(os.path.join(repo, ".daw-state.json"), "w").write("{}")\n'
          '        return "IDLE"\n')),
    ("a version 1 .daw/config.yml is refused as too old",
     edit("daw/scripts/daw_config.py",
          '    if _same(data.get("version"), 1):\n        _flat(data, lines)\n',
          '    if _same(data.get("version"), 1):\n'
          '        raise Invalid("%s: version 1 is no longer read" % label)\n')),
    ("a changed rule is refused for its version even after it moved",
     edit("scripts/check_versions.py",
          '                if m and m.group(1) == now:\n', '                if m:\n')),
    ("out of IDLE, a paused ticket is asked for --ticket and not told that a resume is what it wants",
     edit("daw/scripts/transition.py",
          '            print("daw-transition: this edge needs --ticket. The history has a paused %s, so "\n'
          '                  "leaving IDLE is either resuming it or opening a different ticket (a "\n'
          '                  "sub-ticket of a split, say) — and the helper cannot tell, while the entry it "\n'
          '                  "writes claims one of them forever. Pass --ticket %s to resume it, or "\n'
          '                  "--ticket <ID> for the new one."\n',
          '            print("daw-transition: this edge needs --ticket (%s is not closed; %s)."\n')),
    ("a tool named twice in one install is refused as one DAW does not know",
     edit("install.sh",
          "TARGETS=\"$(printf '%s\\n' $TARGETS | awk '!seen[$0]++' | tr '\\n' ' ')\"\n",
          "TARGETS=\"$(printf '%s\\n' $TARGETS | awk '{ print seen[$0]++ ? $0 \"-again\" : $0 }' | tr '\\n' ' ')\"\n")),
    ("the panel of pending sub-tickets fires in every phase, not only at IDLE",
     edit("daw/scripts/session-boot.py",
          '    if phase == "IDLE":\n        # `started`', '    if True:\n        # `started`')),
    ("a recipe's trust_note is never printed, so the pipeline looks installed and enforces nothing",
     edit("scripts/install_target.py",
          '    note = recipe.get("trust_note")\n', '    note = None\n')),
    ("a repository where nothing was recorded is read as one whose run was erased",
     edit("daw/scripts/validate-transition.py",
          '    if not recorded:\n        return\n    if not os.path.exists(state_path):\n',
          '    if not os.path.exists(state_path):\n')),
    ("Codex is installed with no pre-write hook",
     delete("adapters/codex/hooks/pre-tool-use.sh")),
    ("Codex is installed with no post-write hook",
     delete("adapters/codex/hooks/post-write.sh")),
    ("a Codex agent's prompt opens a string its TOML never closes",
     edit("scripts/install_target.py",
          '    lines.append("developer_instructions = " + TOML_FENCE)\n',
          '    lines.append(\'developer_instructions = "\')\n')),
    ("the QUICK-FIX budget counts the documents its own phases commit",
     edit("daw/scripts/validate-transition.py",
          '"--", ".", ":(exclude)docs/daw/", timeout=10).out\n',
          '"--", ".", timeout=10).out\n')),
    ("the last unit of the suite is pinned to more checks than it runs",
     edit_re("scripts/totals.d/base.txt", r"^checks ran-in-full \d+$", "checks ran-in-full 9",
             "the ran-in-full unit's pin in totals.d/base.txt")),
    ("a unit's boundary is never reached, so a shard that owes it runs nothing of it",
     edit("scripts/verify_install.sh", "\nif unit claims; then", "\nif false; then")),
    ("the preflight's loop is written another way, so a unit run without it asserts no tool",
     edit("scripts/verify_install.sh",
          "\nfor TOOL in git python3 rsync node claude; do\n",
          "\nfor TOOL in git python3 rsync node claude\ndo\n")),
    ("--check-anchors accepts a fault that leaves the file it breaks unable to parse",
     edit("scripts/mutate.py",
          '    except SyntaxError as exc:\n'
          '        return exc.msg, (exc.lineno or 1) + mutated.count("\\n", 0, first)\n',
          '    except SyntaxError:\n        pass\n', last=True)),
    ("one repository the forge cannot serve ends the whole sweep with no account",
     edit("daw/scripts/family_catalog.py",
          '    print("family_catalog: %d repos listados por el forge',
          '    if unreachable:\n        return 2\n'
          '    print("family_catalog: %d repos listados por el forge')),
    ("the warning about a retired key is printed where the settings are read",
     edit("daw/scripts/daw_config.py",
          '              "Remove it from the file." % (path, key, RETIRED[key]), file=sys.stderr)\n',
          '              "Remove it from the file." % (path, key, RETIRED[key]))\n')),
    ("a shipped change is refused for the product's version even after it moved",
     edit("scripts/check_versions.py",
          '                if old_pv is not None and old_pv == pv:\n',
          '                if old_pv is not None:\n')),
    ("the branch rules stop ruling out git pull",
     edit_re("daw/rules/branches.instructions.md", r" — do not `git pull`| Never `git pull` to\n",
             "", "the rule against git pull", count=0)),
    ("the session boot announces a state it cannot read as idle",
     edit("daw/scripts/session-boot.py",
          '    except (OSError, ValueError):\n        return "UNREADABLE"\n',
          '    except (OSError, ValueError):\n        return "IDLE"\n')),
    ("a part of tests/ is handed a file the tree does not have, and pytest runs none",
     edit("scripts/suite_shards.py",
          '                            "--", *files], cwd=root',
          '                            "--", *files, "tests/no_such_file.py"], cwd=root')),
    # #234: how the tests start, wait for and read a running program. One fault
    # for each rule of tests/live.py, of the check that nothing else does it and
    # of the fake tool's held step, killed by tests/test_live.py or
    # tests/test_live_rule.py (RULES_234).
    ("#234 read: a last line that is half written is read",
     edit("tests/live.py",
          'whole = fh.read().rpartition(b"\\n")[0]\n',
          "whole = fh.read()\n")),
    ("#234 read: a broken line in the middle is skipped",
     edit("tests/live.py",
          '            raise AssertionError("%s:%d: not a JSON line (%s): %r" % (path, number, why, line))\n',
          "            continue\n")),
    ("#234 wait: a program that ended is waited for",
     edit("tests/live.py",
          "found = _look(met, over=lambda: self.code is not None)\n",
          "found = _look(met)\n")),
    ("#234 wait: a wait for what the test did not start ends in silence at the limit",
     edit("tests/live.py",
          "    if not found:\n"
          '        raise AssertionError("%s never happened in %s seconds" % (what, LIMIT))\n',
          "")),
    ("#234 failure: it loses the program's exit code",
     edit("tests/live.py",
          "            what, why, self.code, self.argv, self.output()))\n",
          '            what, why, "?", self.argv, self.output()))\n')),
    ("#234 failure: it loses the program's output",
     edit("tests/live.py",
          "            what, why, self.code, self.argv, self.output()))\n",
          '            what, why, self.code, self.argv, ""))\n')),
    ("#234 failure: it does not say what was waited for",
     edit("tests/live.py",
          "            what, why, self.code, self.argv, self.output()))\n",
          '            "it", why, self.code, self.argv, self.output()))\n')),
    ("#234 end: a tool the program started outlives the limit",
     edit("tests/live.py",
          "if parent in mine or group in groups}\n",
          "if group in groups}\n")),
    ("#234 end: a test that fails leaves its program running",
     edit("tests/live.py",
          "    finally:\n        program.end()\n",
          "    finally:\n        pass\n")),
    ("#234 refused: a test may sleep",
     edit("tests/test_live_rule.py", '    "time.sleep": "wait for', '    "time.doze": "wait for')),
    ("#234 refused: a test may start a thread",
     edit("tests/test_live_rule.py", '    "threading": "run it', '    "threads": "run it')),
    ("#234 refused: a test may start a program and leave it",
     edit("tests/test_live_rule.py",
          '    "subprocess.Popen": "`live.start(argv)`',
          '    "subprocess.Start": "`live.start(argv)`')),
    ("#234 refused: a call inside a program held as text is not seen",
     edit("tests/test_live_rule.py",
          "            for call in IN_TEXT.findall(node.value):\n",
          "            for call in []:\n")),
    ("#234 exceptions: one call's exception covers its whole file",
     edit("tests/test_live_rule.py",
          "if only in (None, call) and _covers(where, rel)}\n",
          "if _covers(where, rel)}\n")),
    ("#234 exceptions: one nothing needs any more passes",
     edit("tests/test_live_rule.py",
          "for where, only, _ in exceptions if (where, only) not in needed]\n",
          "for where, only, _ in exceptions if False]\n")),
    ("#234 order: a held step of the fake tool goes on by itself",
     edit("tests/fixtures/fake_tool.py",
          '            sys.exit("block %s was held for %s seconds and no test let it go" % (block, held))\n',
          "            break\n")),
    # #236: how a script asks git and the forges, and what it does when it could
    # not. One fault for each rule: what ask.py takes for an answer, that a guard
    # refuses, that a notice does not, the two reports of the issue and the check
    # that nothing else starts them, killed by the tests RULES_236 names.
    ("#236 ask: a value of a question nobody could ask reads as empty",
     edit("daw/scripts/ask.py",
          '        if self.failure is not None:\n'
          '            raise self.failure\n'
          '        return value\n',
          '        if self.failure is not None:\n'
          '            return value or ""\n'
          '        return value\n')),
    ("#236 ask: a complaint beside an exit the caller named is still a no",
     edit("daw/scripts/ask.py",
          '        return opts["act"] or said is None\n',
          '        return True\n')),
    ("#236 ask: a sentence that only quotes a known no is one",
     edit("daw/scripts/ask.py",
          '    return any(known.match(said) for known in opts["known"])\n',
          '    return any(known.search(_text(err)) for known in opts["known"])\n')),
    ("#236 ask: what the program started outlives the limit",
     edit("daw/scripts/ask.py",
          '            os.killpg(proc.pid, signal.SIGKILL)\n',
          '            proc.kill()\n')),
    ("#236 ask: git may stop to ask a person",
     edit("daw/scripts/ask.py",
          '               GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")\n',
          '               GH_PROMPT_DISABLED="1")\n')),
    ("#236 ask: a reason carries the credentials of a URL",
     edit("daw/scripts/ask.py",
          '    text = _USER_OF_URL.sub(r"\\1", daw_worker.scrub(str(text)))\n',
          '    text = daw_worker.scrub(str(text))\n')),
    ("#236 ask: a command goes on past a question nobody caught",
     edit("daw/scripts/ask.py",
          '        print("%s: %s." % (name, why), file=sys.stderr)\n'
          '        return 2\n',
          '        print("%s: %s." % (name, why), file=sys.stderr)\n'
          '        return 0\n')),
    ("#236 answers: a folder that is not a repository is a failure",
     edit("daw/scripts/ask.py",
          '        return not _holds_a_repository(where)\n',
          '        return False\n')),
    ("#236 answers: a broken repository is one that is not there",
     edit("daw/scripts/ask.py",
          '        return not _holds_a_repository(where)\n',
          '        return True\n')),
    ("#236 answers: a detached HEAD cannot be asked about",
     edit("daw/scripts/ask.py",
          '"symbolic-ref", "--quiet", "--short", "HEAD", no=(1,), timeout=10)',
          '"symbolic-ref", "--quiet", "--short", "HEAD", timeout=10)')),
    ("#236 answers: a commit git cannot read has no such file",
     edit("daw/scripts/ask.py",
          '    if commit(root, rev, timeout) is not None:\n',
          '    if False:\n')),
    ("#236 guards: the hook lets through what it could not look at",
     edit("daw/scripts/hook-gate.py",
          '    deny(dialect, "DAW refused this, because it could not look: %s." % why)\n',
          '    allow(dialect)\n')),
    ("#236 guards: after a command, a question that failed is no finding",
     edit("daw/scripts/hook-gate.py",
          '        (report_post if dialect in POST_CANNOT_BLOCK else deny)(dialect, reason)\n',
          '        allow(dialect)\n')),
    ("#236 guards: a gate whose evidence could not be asked for is claimed",
     edit("daw/scripts/validate-transition.py",
          '                reason = "the %s gate is not claimed, because %s." % (gate, why)\n',
          '                reason = None\n')),
    ("#236 guards: the pr gate passes when its forge could not be asked",
     edit("daw/scripts/validate-transition.py",
          '    if known:\n'
          '        return ("the pr gate asks',
          '    if False:\n'
          '        return ("the pr gate asks')),
    ("#236 guards: the pr gate says nothing where no forge can be asked",
     edit("daw/scripts/validate-transition.py",
          '    ask.notice("the pr gate rests on the record alone',
          '    (lambda *_: None)("the pr gate rests on the record alone')),
    ("#236 guards: a receipt whose number the forge has nothing under locks the ticket",
     edit("daw/scripts/forge.py",
          'root, TIMEOUT, (ask.GH_NO_PR,))\n',
          'root, TIMEOUT)\n')),
    ("#236 guards: a hook waits for git longer than its tool waits for the hook",
     edit("daw/scripts/hook-gate.py",
          '    if ask.toplevel(repo or ".", timeout=10) is None:\n',
          '    if ask.toplevel(repo or ".") is None:\n')),
    ("#236 guards: a run commits what it could not search for credentials",
     edit("daw/scripts/daw_run.py",
          '    except ask.CouldNotAsk as why:\n'
          '        raise Refused("which files the run changed',
          '    except ask.CouldNotAsk as why:\n'
          '        return []\n'
          '        raise Refused("which files the run changed')),
    ("#236 guards: a clone nobody could look at is written",
     edit("daw/scripts/family_catalog.py",
          '                  % (r["name"], why))\n'
          '            continue\n',
          '                  % (r["name"], why))\n'
          '            head, default, mid_ticket = "", "", False\n')),
    ("#236 guards: a broken git stops a repository with no ticket",
     edit("daw/scripts/daw_state.py",
          '    if names and branch is None:\n',
          '    if branch is None:\n')),
    ("#236 notices: a hook that only records refuses",
     edit("daw/scripts/hook-gate.py",
          'NEVER_REFUSES = ("subagent", "turn", "stop")\n',
          'NEVER_REFUSES = ()\n')),
    ("#236 notices: one that could not look says nothing",
     edit("daw/scripts/ask.py",
          '        print(said, file=sys.stderr)\n',
          '        pass\n')),
    ("#236 index: a row nobody could read is of the initiative's own ticket",
     edit("daw/scripts/family_index_pr.py",
          '    if not got.asked:\n'
          '        return None, unread % got.failure\n',
          '    if not got.asked:\n'
          '        return ticket, None\n')),
    ("#236 family: a clone whose fetch failed is a plain one",
     edit("daw/scripts/family_impact.py",
          '        return sha, files, OLD_COPY % (dest, stale) if stale else "clone at %s" % dest\n',
          '        return sha, files, "clone at %s" % dest\n')),
    ("#236 family: the ticket's repository is fetched whatever git said",
     edit("daw/scripts/family_impact.py",
          '        if stale:\n'
          '            return NOT_CURRENT % stale\n',
          "")),
    ("#236 blockers: a part git cannot read hides another that is open",
     edit("daw/scripts/daw_blockers.py",
          '        except ask.CouldNotAsk as could_not:  # of this part alone: the others still count\n',
          '        except ZeroDivisionError as could_not:\n')),
    ("#236 family: a record nobody could read is not said",
     edit("daw/scripts/family_next.py",
          '    if note:\n'
          '        # The index answers below, and a record nobody could read may say more.\n',
          '    if False:\n')),
    ("#236 check: a script may start git by itself",
     edit("tests/test_ask_rule.py",
          '            if program is not None and program not in USE:\n',
          '            if program is not None:\n')),
    ("#236 check: a program that cannot be read passes",
     edit("tests/test_ask_rule.py",
          '            if program is not None and program not in USE:\n',
          '            if program not in USE:\n')),
    ("#236 check: an exception whose call is gone passes",
     edit("tests/test_ask_rule.py",
          '"EXCEPTIONS" % e[:2] for e in exceptions if e[:2] not in needed]\n',
          '"EXCEPTIONS" % e[:2] for e in exceptions if False]\n')),
    ("#236 check: a function that asks and says nothing of itself passes",
     edit("tests/test_ask_rule.py",
          '            if (name, function) not in asks:\n',
          '            if False:\n')),
    # #243: `live.alive` looks twice, and a process may be reaped in between.
    ("a process reaped between the two looks is alive",
     edit("tests/live.py",
          '        return not os.path.exists(STAT % "self")\n',
          "        return True\n")),
    ("with no /proc every process is gone",
     edit("tests/live.py",
          '        return not os.path.exists(STAT % "self")\n',
          "        return False\n")),
    # #246: a test file with no measured cost weighs a guess, and a guess is no reason to refuse.
    ("a guess for a test file nobody has measured refuses the suite's plan again",
     edit("scripts/suite_shards.py",
          "    heaviest = max((u for u, _ in table), key=lambda u: measured[u])\n",
          "    measured = weights\n    heaviest = max((u for u, _ in table), key=lambda u: measured[u])\n")),
    # #248: git cleans nothing up behind a test. One fault for each key in the two
    # places of tests/conftest.py, for what the machine passes to git, for each
    # refusal of tests/test_git_maintenance_rule.py, for how far it reads and for
    # its exceptions, killed by the tests RULES_248 names.
    ("#248 environment: maintenance.auto is as git has it",
     edit("tests/conftest.py",
          'OFF = (("maintenance.auto", "false"), ("gc.auto", "0"))\n',
          'OFF = (("gc.auto", "0"),)\n')),
    ("#248 environment: gc.auto is as git has it",
     edit("tests/conftest.py",
          'OFF = (("maintenance.auto", "false"), ("gc.auto", "0"))\n',
          'OFF = (("maintenance.auto", "false"),)\n')),
    ("#248 environment: what the machine already passes to git is lost",
     edit("tests/conftest.py",
          "    given = int(environ.get(COUNT) or 0)\n",
          "    given = 0\n")),
    ("#248 template: a new repository does not say maintenance.auto",
     edit("tests/conftest.py",
          '        fh.write("[maintenance]\\n\\tauto = false\\n")\n',
          "")),
    ("#248 template: a new repository does not say gc.auto",
     edit("tests/conftest.py",
          '        fh.write("[gc]\\n\\tauto = 0\\n")\n',
          "")),
    ("#248 refused: a test may turn a key on",
     edit("tests/test_git_maintenance_rule.py",
          "            elif not all(is_off(key, o) for o in after):\n",
          "            elif False:\n")),
    ("#248 refused: a test may touch the variables",
     edit("tests/test_git_maintenance_rule.py",
          "        if names:\n            self.touched(",
          "        if False:\n            self.touched(")),
    ("#248 refused: a process may be given an environment of its own",
     edit("tests/test_git_maintenance_rule.py",
          "        if not self.built(f, value):\n",
          "        if False:\n")),
    ("#248 refused: a test may empty os.environ",
     edit("tests/test_git_maintenance_rule.py",
          "        if said:\n            self.refuse(f, node.lineno, ENVIRON,",
          "        if False:\n            self.refuse(f, node.lineno, ENVIRON,")),
    ("#248 read: a program held as text is not",
     edit("tests/test_git_maintenance_rule.py",
          "            if not text.strip(UNREAD):\n",
          "            if text:\n")),
    ("#248 read: who calls a helper that hands its environment on is not",
     edit("tests/test_git_maintenance_rule.py",
          "            self.handed.append((f, value, name))\n",
          "            pass\n")),
    ("#248 exceptions: one covers its whole file",
     edit("tests/test_git_maintenance_rule.py",
          "        if any((rel, what) == e[:2] for e in exceptions):\n",
          "        if any(rel == e[0] for e in exceptions):\n")),
    ("#248 exceptions: one nothing needs any more passes",
     edit("tests/test_git_maintenance_rule.py",
          "                   if (where, what) not in needed]\n",
          "                   if False]\n")),
    # #250: the levels of a project's tests. One fault for each rule of `tests.levels`
    # and for what reads and writes them, killed by tests/test_levels.py and
    # tests/test_daw_config_levels.py.
    ("#250 unasked: a repository drops a level its organization asks for",
     edit("daw/scripts/daw_config.py",
          "    if asks in setter and setter[asks][2]:\n",
          "    if False:\n")),
    ("#250 unasked: it loads on a key with no list beside it that asks",
     edit("daw/scripts/daw_config.py",
          '        if how == "unasked" and not (parent is not None',
          '        if False and not (parent is not None')),
    ("#250 none: it may have another key beside it",
     edit("daw/scripts/daw_config.py",
          "    if beside:\n", "    if False:\n")),
    ("#250 none: its reason may be blank",
     edit("daw/scripts/daw_config.py",
          "    if isinstance(data[key], str) and not data[key].strip():\n",
          "    if False:\n")),
    ("#250 form: a level the lower file does not need keeps what the higher one set",
     edit("daw/scripts/daw_config.py",
          '    return [k for k in setter if k.startswith(dotted + ".") and k != alone]\n',
          "    return []\n")),
    ("#250 form: a level the lower file sets up keeps the higher one's none",
     edit("daw/scripts/daw_config.py",
          "        return [alone] if alone in setter else []\n",
          "        return []\n")),
    ("#250 paths: a level's test files are production files",
     edit("daw/scripts/daw_tests.py",
          "    if not of_levels:\n", "    if True:\n")),
    ("#250 blocks: a level that does not say so blocks",
     edit("daw/scripts/daw_levels.py",
          'given.get("blocks") is True', 'given.get("blocks") is not False')),
    ("#250 init: --levels yes writes over levels already set",
     edit("daw/scripts/daw_init.py",
          '    if tests and "levels" in tests:\n', "    if False:\n")),
    # #251: a test says its level, and F-SPEC-27 judges it. One fault for each branch of
    # the rule, for the mark and for the receipt's line, killed by tests/test_levels.py.
    ("#251 mark: a parenthesis that holds prose is a level",
     edit("daw/scripts/daw_levels.py",
          "        if not said or any(w not in LEVELS for w in said):\n",
          "        if not said:\n")),
    ("#251 mark: a test with two marks is read by its first",
     edit("daw/scripts/daw_levels.py",
          "        levels, at = levels + said, m.end()\n",
          "        return said[:1]\n")),
    ("#251 mark: a fix-plan's bullet with two tests is read by its first",
     edit("daw/scripts/daw_levels.py",
          "for m in whole or named[:1]]\n",
          "for m in named[:1]]\n")),
    ("#251 F-SPEC-27: a test with no level or with two passes",
     edit("daw/scripts/validate_spec.py",
          "    if unmarked:\n",
          "    if False:\n")),
    ("#251 F-SPEC-27: a plan whose tests cannot be read passes",
     edit("daw/scripts/validate_spec.py",
          "    if not tests:\n        unmarked",
          "    if False:\n        unmarked")),
    ("#251 F-SPEC-27: a test outside its level's paths passes",
     edit("daw/scripts/validate_spec.py",
          "    if outside:\n",
          "    if False:\n")),
    ("#251 F-SPEC-27: a bare name is under any level's paths",
     edit("daw/scripts/daw_levels.py",
          'None if any(under(f, paths) for f in listed[t["block"]]) else (',
          "None if True else (")),
    ("#251 F-SPEC-27: a fix-plan's bare name is under any level's paths",
     edit("daw/scripts/daw_levels.py",
          '            why = "it names no file (write it whole, `<file>::<name>`), so nothing says it is"\n',
          "            why = None\n")),
    ("#251 F-SPEC-27: `..` leads a test out of its level's paths",
     edit("daw/scripts/daw_levels.py",
          "    return daw_tests.is_test_file(block_graph.normal(file), paths)\n",
          "    return daw_tests.is_test_file(file, paths)\n")),
    ("#251 F-SPEC-27: a file that asks for a level no test has passes",
     edit("daw/scripts/validate_spec.py",
          '    if untested:\n        fail("F-SPEC-27"',
          '    if False:\n        fail("F-SPEC-27"')),
    ("#251 F-SPEC-27: the files a fix-plan's steps change ask for nothing",
     edit("daw/scripts/validate_spec.py",
          "    if not blocks:\n        for step",
          "    if False:\n        for step")),
    ("#251 F-SPEC-27: a test file asks for a level",
     edit("daw/scripts/validate_spec.py",
          " for f in _changed_files(text, blocks) if not under(f, test_paths)]\n",
          " for f in _changed_files(text, blocks)]\n")),
    ("#251 F-SPEC-27: a level not set up says nothing",
     edit("daw/scripts/validate_spec.py",
          '        if asking and not given["paths"]:\n',
          "        if False:\n")),
    ("#251 F-SPEC-27: `blocks` does not stop a ticket",
     edit("daw/scripts/validate_spec.py",
          '            if given["blocks"]:\n',
          "            if False:\n")),
    ("#251 F-SPEC-27: a setting that cannot be read is no setting",
     edit("daw/scripts/validate_spec.py",
          "    except daw_config.Invalid as why:\n        fail(",
          "    except daw_config.Invalid as why:\n        ok(")),
    ("#251 F-SPEC-27: a Spec approved before is asked for the mark",
     edit("daw/scripts/validate_spec.py",
          "    if daw_receipt.approved_before_levels(repo, name):\n",
          "    if False:\n")),
    ("#251 receipt: with no levels declared it is not the one it was",
     edit("daw/scripts/validate_spec.py",
          'the project declares no `tests.levels`")\n            return None\n',
          'the project declares no `tests.levels`")\n            return 0\n')),
    ("#251 receipt: it does not say how many tests were judged",
     edit("daw/scripts/validate_spec.py",
          "levels=levels_value))",
          "levels=None))")),
    ("#251 receipt: daw verify does not compare the tests that were judged",
     edit("daw/scripts/daw_verify.py",
          '"tests", "depends", "levels"):\n',
          '"tests", "depends"):\n')),
    # #252: VERIFY refuses a test the change lost, and says when the levels were
    # not checked. One fault for each rule of F-VER-09 and F-VER-10, killed by
    # tests/test_levels.py.
    ("#252 verdict: with no tests.levels it does not say the levels were not checked",
     edit("daw/scripts/daw_levels.py",
          '        return [(RUNS, "warn", "the test levels were not checked',
          '        return [] and [(RUNS, "warn", "the test levels were not checked')),
    ("#252 verdict: with levels it does not say their runs are not proven",
     edit("daw/scripts/daw_levels.py",
          '        return out + [(soft, "%s%s: `tests.local.command`',
          '        return [] and [(soft, "%s%s: `tests.local.command`')),
    ("#252 VERIFY no longer asks F-VER-09 and F-VER-10",
     edit("daw/scripts/validate_verify.py",
          "in daw_levels.verify_findings(_root, _tk, spec_text):", "in ():")),
    ("#252 F-VER-10: a removed test passes",
     edit("daw/scripts/daw_levels.py",
          "        removed = max(0, sum(gone.values()))\n", "        removed = 0\n")),
    ("#252 F-VER-10: a newly skipped test passes",
     edit("daw/scripts/daw_levels.py",
          "        skipped = max(0, sum(live.values()) - removed)\n", "        skipped = 0\n")),
    ("#252 F-VER-10: a test that moves to another test file is removed",
     edit("daw/scripts/daw_levels.py",
          "        removed = max(0, sum(gone.values()))\n",
          "        removed = sum(max(0, n) for n in gone.values())\n")),
    ("#252 F-VER-10: a file git no longer holds counts while it is on the disk",
     edit("daw/scripts/daw_levels.py",
          'there or not status.startswith(b"D")', "True")),
    ("#252 criterion: one that asks for it excuses nothing",
     edit("daw/scripts/daw_levels.py",
          "            if by:\n", "            if False:\n")),
    ("#252 criterion: one that only names the test excuses it",
     edit("daw/scripts/daw_levels.py",
          '    return _ASKS[how].search(_QUOTED.sub(" ", said)) is not None\n', "    return True\n")),
    ("#252 criterion: one that asks to skip the test excuses its removal",
     edit("daw/scripts/daw_levels.py",
          "    return _ASKS[how].search(", "    return _ASKS[SKIPPED].search(")),
    ("#252 criterion: a title that is plain words counts in any sentence",
     edit("daw/scripts/daw_levels.py",
          '    if re.fullmatch(r"\\w+[?!]?", name) and', "    if True or")),
    ("#252 unknown: with no merge base nothing is refused",
     edit("daw/scripts/daw_levels.py",
          '            return [("fail", "whether a test was removed',
          '            return [("warn", "whether a test was removed')),
    ("#252 unknown: a file in a language nobody reads is not named",
     edit("daw/scripts/daw_levels.py",
          "    if unread:\n", "    if False:\n")),
    ("#252 names: a test that is commented out is still there",
     edit("daw/scripts/daw_test_names.py",
          "            out.append(_blank(body))\n", "            out.append(body)\n")),
    ("#252 names: a skip on a group does not cover the tests in it",
     edit("daw/scripts/daw_test_names.py",
          '        if scope["what"] == "group" and scope["skipped"]:\n', "        if False:\n")),
    # #253: each test runs and is proven at its level. One fault for each way a run picks
    # its command, for what the receipts record and for each branch of F-VER-09, killed by
    # tests/test_levels_flow.py and, for `daw blocks`, tests/test_parallel_blocks.py.
    ("#253 level: its tests run with the project's own command",
     edit("daw/scripts/daw_tests.py",
          "    return dict(local, **own)\n",
          "    return local\n")),
    ("#253 level: its command takes the other runner's select",
     edit("daw/scripts/daw_tests.py",
          '        own.setdefault("select", "{tests}")\n',
          "        pass\n")),
    ("#253 level: a bare name is looked for under any level's paths",
     edit("daw/scripts/daw_tests.py",
          'for key in ("command", "select", "paths") if',
          'for key in ("command", "select") if')),
    ("#253 level: a test with no single level is run by nobody",
     edit("daw/scripts/daw_tests.py",
          "    for level in (*daw_levels.LEVELS, None):\n",
          "    for level in daw_levels.LEVELS:\n")),
    ("#253 level: a test with two levels runs at its first",
     edit("daw/scripts/daw_tests.py",
          "levels[0] if len(levels) == 1 else None",
          "levels[0] if levels else None")),
    ("#253 level: a skip does not say whose command could not start",
     edit("daw/scripts/daw_tests.py",
          "    return why if level is None else ",
          "    return why if True else ")),
    ("#253 red: a level that cannot start hides a test that already passes",
     edit("daw/scripts/daw_tests.py",
          '            skipped[level] = _at(level, got["skipped"])\n            continue\n',
          '            return _skip(root, ticket, "red", number, local, ids, _at(level, got["skipped"]))\n')),
    ("#253 red: a level that cannot start leaves a red receipt",
     edit("daw/scripts/daw_tests.py",
          "    if skipped:\n        return _skip(",
          "    if False:\n        return _skip(")),
    ("#253 red: a run does not say at which level it was",
     edit("daw/scripts/daw_tests.py",
          '{} if levels is None else {"level": level}',
          '{} if levels is None else {"level": None}')),
    ("#253 red: with no tests.levels the receipt is not the one it was",
     edit("daw/scripts/daw_tests.py",
          '    if levels is not None:\n        body["levels"]',
          '    if True:\n        body["levels"]')),
    ("#253 green: a level that cannot start hides a failure of the others",
     edit("daw/scripts/daw_tests.py",
          "                if level is None:\n",
          "                if True:\n")),
    ("#253 green: a level that cannot start leaves a green receipt",
     edit("daw/scripts/daw_tests.py",
          "    if skipped:\n        raise Skipped(",
          "    if False:\n        raise Skipped(")),
    ("#253 green: a failure does not say at which level it was",
     edit("daw/scripts/daw_tests.py",
          '(" at the level `%s`" % level if level else "")',
          '""')),
    ("#253 green: with no tests.levels the receipt is not the one it was",
     edit("daw/scripts/daw_tests.py",
          '        if levels is not None:\n            body["levels"]',
          '        if True:\n            body["levels"]')),
    ("#253 green: the run of the tests with no level is not recorded",
     edit("daw/scripts/daw_tests.py",
          '        body.update({"block_run"',
          '        dict({"block_run"')),
    ("#253 blocks: an attempt runs every test with the project's own command",
     edit("daw/scripts/daw_blocks.py",
          'self.levels, "Block %d"',
          'None, "Block %d"')),
    ("#253 blocks: the last run of every block records no level",
     edit("daw/scripts/daw_blocks.py",
          "self.local, self.levels, self._asked,",
          "self.local, None, self._asked,")),
    ("#253 F-VER-09: a test outside its level's paths passes",
     edit("daw/scripts/daw_levels.py",
          "why in wrong))] if wrong else []",
          "why in wrong))] if False else []")),
    ("#253 F-VER-09: nothing is said of a fix-plan's runs",
     edit("daw/scripts/daw_levels.py",
          '        return out + [("warn", "%s: `daw test` runs',
          '        return out or [] and [("warn", "%s: `daw test` runs')),
    ("#253 F-VER-09: a test with no red run passes",
     edit("daw/scripts/daw_levels.py",
          "            if lacking:\n",
          '            if lacking and kind != "red":\n')),
    ("#253 F-VER-09: a test with no green run passes",
     edit("daw/scripts/daw_levels.py",
          "            if lacking:\n",
          '            if lacking and kind != "green":\n')),
    ("#253 F-VER-09: a run at another level is taken for one at its own",
     edit("daw/scripts/daw_levels.py",
          't["test"] not in (at.get(level) or {}).get("tests", []):',
          't["test"] not in [n for own in at.values() for n in own["tests"]]:')),
    ("#253 F-VER-09: a receipt with another result proves the level",
     edit("daw/scripts/daw_levels.py",
          '(got.get("levels") or {}) if got.get("result") == kind else {}',
          '(got.get("levels") or {})')),
    ("#253 F-VER-09: a skipped run is not said",
     edit("daw/scripts/daw_levels.py",
          "    if skipped:\n        out.append((soft",
          "    if False:\n        out.append((soft")),
    ("#253 F-VER-09: tests.local.required refuses no skipped run",
     edit("daw/scripts/daw_levels.py",
          '`tests.local.required` is true") if strict else',
          '`tests.local.required` is true") if False else')),
    ("#253 F-VER-09: a test with no single level is not named",
     edit("daw/scripts/daw_levels.py",
          '    if unmarked:\n        out.append(("warn"',
          '    if False:\n        out.append(("warn"')),
    ("#253 F-VER-09: a test proven at its level is not said",
     edit("daw/scripts/daw_levels.py",
          "    if not out:\n        count",
          "    if False:\n        count")),
    # #258: the steps a change owes. One fault for each rule of `daw_steps.owed`, for each
    # kind of a path, for each way one cannot be judged and for each merge of `steps.*`,
    # killed by tests/test_steps_paths.py, tests/test_steps_unknown.py and
    # tests/test_steps_config.py.
    ("#258 every change: the commit and the pull request are not owed",
     edit("daw/scripts/daw_steps.py",
          '    owe(("commit", "pr"), "every change")\n',
          '')),
    ("#258 type: a FEAT owes no change nor spec",
     edit("daw/scripts/daw_steps.py",
          '"FEAT": ("change", "spec")',
          '"FEAT": ()')),
    ("#258 type: a BUG owes no cause nor bug-test",
     edit("daw/scripts/daw_steps.py",
          '"BUG": ("cause", "bug-test"), "DOC"',
          '"BUG": (), "DOC"')),
    ("#258 type: a DOC owes a spec by itself",
     edit("daw/scripts/daw_steps.py",
          '"DOC": (),',
          '"DOC": ("spec",),')),
    ("#258 type: a TASK owes a spec by itself",
     edit("daw/scripts/daw_steps.py",
          '"TASK": ()}',
          '"TASK": ("spec",)}')),
    ("#258 type: documentation alone owes what its type owes",
     edit("daw/scripts/daw_steps.py",
          '    if not files or any(k is None or k[0] != "documentation" for k in kinds.values()):\n',
          '    if True:\n')),
    ("#258 type: one document among other files takes its steps away",
     edit("daw/scripts/daw_steps.py",
          'any(k is None or k[0] != "documentation"',
          'all(k is None or k[0] != "documentation"')),
    ("#258 bug-files: a BUG over the limit owes no spec",
     edit("daw/scripts/daw_steps.py",
          '        if len(counted) > limit:\n',
          '        if False:\n')),
    ("#258 bug-files: the limit of the config is not read",
     edit("daw/scripts/daw_steps.py",
          '(data.get("steps") or {}).get("bug-files", BUG_FILES)',
          'BUG_FILES')),
    ("#258 bug-files: the default is another",
     edit("daw/scripts/daw_steps.py",
          'BUG_FILES = 3 ',
          'BUG_FILES = 4 ')),
    ("#258 bug-files: the tests count",
     edit("daw/scripts/daw_steps.py",
          '                   and not _match(p, facts.get("tests", TESTS))]\n',
          '                   ]\n')),
    ("#258 bug-files: the documentation counts",
     edit("daw/scripts/daw_steps.py",
          'if k and k[0] != "documentation"\n',
          'if k\n')),
    ("#258 owe: a step asked for by name is not owed",
     edit("daw/scripts/daw_steps.py",
          '    owe(added, "asked for by name (`--owe`)")\n',
          '')),
    ("#258 verify: a spec is owed without its verify",
     edit("daw/scripts/daw_steps.py",
          '(("spec", "verify"), ("verify", "spec"))',
          '(("verify", "spec"),)')),
    ("#258 verify: a verify is owed without its spec",
     edit("daw/scripts/daw_steps.py",
          '(("spec", "verify"), ("verify", "spec"))',
          '(("spec", "verify"),)')),
    ("#258 order: the steps come in the order they were asked for",
     edit("daw/scripts/daw_steps.py",
          '[out[step] for step in STEPS if step in out]',
          'list(out.values())')),
    ("#258 kind sensitive: it owes no threat model",
     edit("daw/scripts/daw_steps.py",
          '("change", "spec", "threat", "test-first", "sast")',
          '("change", "spec", "test-first", "sast")')),
    ("#258 kind interface: it owes no change",
     edit("daw/scripts/daw_steps.py",
          '"interface": ("change", "spec",',
          '"interface": ("spec",')),
    ("#258 kind instructions: it owes no spec",
     edit("daw/scripts/daw_steps.py",
          '"instructions": ("spec", ',
          '"instructions": (')),
    ("#258 kind code: it owes no test nor SAST",
     edit("daw/scripts/daw_steps.py",
          '"code": ("test-first", "sast")',
          '"code": ()')),
    ("#258 kind documentation: it owes a test",
     edit("daw/scripts/daw_steps.py",
          '"documentation": ()',
          '"documentation": ("test-first",)')),
    ("#258 kind sensitive: no built-in glob finds its files",
     json_edit("daw/rules/path-rules.json",
               lambda d: d.update({"sensitive": ["nothing"]}))),
    ("#258 kind interface: no built-in glob finds its files",
     json_edit("daw/rules/path-rules.json",
               lambda d: d.update({"interface": ["nothing"]}))),
    ("#258 kind instructions: no built-in glob finds its files",
     json_edit("daw/rules/path-rules.json",
               lambda d: d.update({"instructions": ["nothing"]}))),
    ("#258 kind code: no built-in glob finds its files",
     json_edit("daw/rules/path-rules.json",
               lambda d: d.update({"code": ["nothing"]}))),
    ("#258 kind documentation: no built-in glob finds its files",
     json_edit("daw/rules/path-rules.json",
               lambda d: d.update({"documentation": ["nothing"]}))),
    ("#258 kind sensitive: what the short lane stops is not all there",
     json_edit("daw/rules/path-rules.json",
               lambda d: d["sensitive"].remove("**/*.env.*/**"))),
    ("#258 kinds: the loosest one counts",
     edit("daw/scripts/daw_steps.py",
          '    for kind in KINDS:\n        glob = by',
          '    for kind in reversed(KINDS):\n        glob = by')),
    ("#258 kinds: the case of a path counts",
     edit("daw/scripts/daw_steps.py",
          '.match(path.lower())',
          '.match(path)')),
    ("#258 kinds: the case of a glob counts",
     edit("daw/scripts/daw_steps.py",
          '_glob_re(g.lower())',
          '_glob_re(g)')),
    ("#258 kinds: a document for people is sensitive by a built-in rule",
     edit("daw/scripts/daw_steps.py",
          'if kind == "documentation" or not for_people else None',
          'if True else None')),
    ("#258 kinds: what an agent obeys is a document for people",
     edit("daw/scripts/daw_steps.py",
          '    for_people = by("built-in", "documentation") and not (\n        by("built-in", "instructions") or by("added", "instructions"))\n',
          '    for_people = by("built-in", "documentation")\n')),
    ("#258 kinds: the rules of the config are not read",
     edit("daw/scripts/daw_steps.py",
          '        glob = by("added", kind)\n',
          '        glob = None\n')),
    ("#258 unknown: a path no rule knows owes nothing more",
     edit("daw/scripts/daw_steps.py",
          '        if kinds[path] is None:\n',
          '        if why:\n')),
    ("#258 unknown: the reason does not name the path",
     edit("daw/scripts/daw_steps.py",
          '% (shown(path), why or "no rule knows it")',
          '% ("a path", why or "no rule knows it")')),
    ("#258 unknown: a cause is owed outside a BUG",
     edit("daw/scripts/daw_steps.py",
          'if type_ == "BUG" or s not in ONLY_BUG]\n',
          ']\n')),
    ("#258 path: an empty one is judged",
     edit("daw/scripts/daw_steps.py",
          '    if not path.strip():\n',
          '    if not path:\n')),
    ("#258 path: an absolute one is judged",
     edit("daw/scripts/daw_steps.py",
          '    if path[0] in "/\\\\" or re.match',
          '    if re.match')),
    ("#258 path: one of a home or of a drive is judged",
     edit("daw/scripts/daw_steps.py",
          '    if path[0] in "/\\\\" or re.match(r"~[^/\\\\]*[/\\\\]|~\\Z|[A-Za-z]:", path):',
          '    if path[0] in "/\\\\":')),
    ("#258 path: one that holds `..` is judged",
     edit("daw/scripts/daw_steps.py",
          '    if ".." in parts:\n',
          '    if False:\n')),
    ("#258 path: one of any length is judged",
     edit("daw/scripts/daw_steps.py",
          '    if len(path) > MAX_PATH:\n',
          '    if False:\n')),
    ("#258 path: one with a control character is judged",
     edit("daw/scripts/daw_steps.py",
          '("Cc", "Cf", "Cs", "Zl", "Zp")',
          '("Cs",)')),
    ("#258 path: one that is not UTF-8 is judged",
     edit("daw/scripts/daw_steps.py",
          '"Cf", "Cs", ',
          '"Cf", ')),
    ("#258 path: a folder is judged",
     edit("daw/scripts/daw_steps.py",
          '    if path[-1] in "/\\\\":\n',
          '    if False:\n')),
    ("#258 path: one git would not write is judged",
     edit("daw/scripts/daw_steps.py",
          '    if "\\\\" in path or "." in parts or "" in parts:\n',
          '    if False:\n')),
    ("#258 path: what the disk says of it is not a reason",
     edit("daw/scripts/daw_steps.py",
          'unjudged(path) or facts.get("unreadable", {}).get(path)',
          'unjudged(path)')),
    ("#258 disk: a link is a file",
     edit("daw/scripts/daw_steps.py",
          '        if os.path.normcase(os.path.realpath(full)) != os.path.normcase(full):\n',
          '        if False:\n')),
    ("#258 disk: a folder on the disk is a file",
     edit("daw/scripts/daw_steps.py",
          '    if stat.S_ISDIR(mode):\n        return "it is unreadable: a folder"\n    return None if stat.S_ISREG(mode)',
          '    return None if stat.S_ISDIR(mode) or stat.S_ISREG(mode)')),
    ("#258 disk: what the system cannot look at is a file",
     edit("daw/scripts/daw_steps.py",
          '        return "it is unreadable: %s" % (why.strerror or why.__class__.__name__)\n',
          '        return None\n')),
    ("#258 print: a path can forge a row",
     edit("daw/scripts/daw_steps.py",
          '"" if row["path"] is None else "  [%s]" % shown(row["path"])',
          '"" if row["path"] is None else "  [%s]" % row["path"]')),
    ("#258 print: with no file it does not say what is decided later",
     edit("daw/scripts/daw_steps.py",
          '    if not whole:\n',
          '    if False:\n')),
    ("#258 rules: a glob that can never match is taken",
     edit("daw/scripts/daw_steps.py",
          '                why = unjudged(glob)\n',
          '                why = None\n')),
    ("#258 rules: built-in ones with no glob are taken",
     edit("daw/scripts/daw_steps.py",
          'isinstance(globs, list) and globs and all(',
          'isinstance(globs, list) and all(')),
    ("#258 config: a repository takes away a rule of steps.paths.sensitive",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["steps"]["properties"]["paths"]["properties"]["sensitive"]
               .update({"x-daw-merge": "own"}))),
    ("#258 config: a repository takes away a rule of steps.paths.interface",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["steps"]["properties"]["paths"]["properties"]["interface"]
               .update({"x-daw-merge": "own"}))),
    ("#258 config: a repository takes away a rule of steps.paths.instructions",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["steps"]["properties"]["paths"]["properties"]["instructions"]
               .update({"x-daw-merge": "own"}))),
    ("#258 config: a repository takes away a rule of steps.paths.code",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["steps"]["properties"]["paths"]["properties"]["code"]
               .update({"x-daw-merge": "own"}))),
    ("#258 config: a repository takes away a rule of steps.paths.documentation",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["steps"]["properties"]["paths"]["properties"]["documentation"]
               .update({"x-daw-merge": "own"}))),
    ("#258 config: a repository raises steps.bug-files",
     json_edit("daw/config.schema.json",
               lambda d: d["properties"]["steps"]["properties"]["bug-files"]
               .update({"x-daw-merge": "own"}))),
    # #156: a ticket is split by part (P1, #265; P2, #266). One fault for each rule of a
    # record by part, of a split's plan and of the PRD's copy, and for each reader that
    # works a part as a ticket of its own (tests/test_split_parts.py).
    ("#156: record: a criterion may be in two parts",
     edit("daw/scripts/daw_tickets.py",
          "            if int(m.group(1)) in taken:\n",
          "            if False:\n")),
    ("#156: record: a part's criterion may be anything",
     edit("daw/scripts/daw_tickets.py",
          "            if not m:\n"
          '                raise Invalid("%s: `%s` is not a criterion',
          "            if False:\n"
          '                raise Invalid("%s: `%s` is not a criterion')),
    ("#156: record: a part may take no criterion",
     edit("daw/scripts/daw_tickets.py",
          '        if not (part["criteria"] or is_dropped(part) or part["status"] in emptied):\n',
          "        if False:\n")),
    ("#156: record: a dropped part has to keep a criterion",
     edit("daw/scripts/daw_tickets.py",
          '        if not (part["criteria"] or is_dropped(part) or part["status"] in emptied):\n',
          '        if not (part["criteria"] or part["status"] in emptied):\n')),
    ("#156: record: the criteria do not add up to the header's count",
     edit("daw/scripts/daw_tickets.py",
          '    if len(taken) + len(dropped) != rec["criteria"]:\n',
          "    if False:\n")),
    ("#156: record: a dropped criterion is lost from the count",
     edit("daw/scripts/daw_tickets.py",
          "            dropped.add(int(m.group(1)))\n",
          "            pass\n")),
    ("#156: record: a criterion may be dropped and taken",
     edit("daw/scripts/daw_tickets.py",
          "        if m and int(m.group(1)) in taken:\n",
          "        if False:\n")),
    ("#156: record: it may say no count and no word on how it was split",
     edit("daw/scripts/daw_tickets.py",
          "        if not rec.get(key):\n",
          "        if False:\n")),
    ("#156: record: how it was split may be any word",
     edit("daw/scripts/daw_tickets.py",
          '    if not _HOW.match(rec["split"]) or cell_problem(rec["split"]):\n',
          '    if cell_problem(rec["split"]):\n')),
    ("#156: record: one by repository may carry what only a part has",
     edit("daw/scripts/daw_tickets.py",
          "            if rec.get(key):\n"
          "                raise Invalid(",
          "            if False:\n"
          "                raise Invalid(")),
    ("#156: record: a letter may be any name",
     edit("daw/scripts/daw_tickets.py",
          "    if not isinstance(letter, str) or not _LETTER.match(letter):\n",
          "    if False:\n")),
    ("#156: record: a letter may have two rows",
     edit("daw/scripts/daw_tickets.py",
          "    if letter in before:\n",
          "    if False:\n")),
    ("#156: record: a part's ticket may be another part's",
     edit("daw/scripts/daw_tickets.py",
          '    if part.get("ticket") != "%s%s" % (ticket, letter):\n',
          "    if False:\n")),
    ("#156: record: a dependency or a status of a part is not checked",
     edit("daw/scripts/daw_tickets.py",
          "            _check_row(part, names, at)\n"
          "            continue\n",
          "            continue\n")),
    ("#156: record: a reader's rules are not asked when it is read",
     edit("daw/scripts/daw_tickets.py",
          "    _check_split(header, where, rows_at, **lines_of)\n",
          "")),
    ("#156: record: a writer's rules are not asked when it is written",
     edit("daw/scripts/daw_tickets.py",
          "    _check_split(rec, where)\n",
          "")),
    ("#156: contract: its owner may be no part",
     edit("daw/scripts/daw_tickets.py",
          "        if owner not in letters:\n",
          "        if False:\n")),
    ("#156: contract: its owner may be a dropped part",
     edit("daw/scripts/daw_tickets.py",
          '        if letters[owner]["status"].startswith("dropped: "):\n',
          "        if False:\n")),
    ("#156: contract: no part has to be who uses it",
     edit("daw/scripts/daw_tickets.py",
          "            if user not in letters:\n",
          "            if False:\n")),
    ("#156: contract: one may be offered twice",
     edit("daw/scripts/daw_tickets.py",
          "        if name in offered:\n",
          "        if False:\n")),
    ("#156: contract: its test may name none",
     edit("daw/scripts/daw_tickets.py",
          '        if not all(contract["test"].partition("::")[::2]):\n',
          "        if False:\n")),
    ("#156: contract: a cell of it may be empty or hold a `|`",
     edit("daw/scripts/daw_tickets.py",
          "            why = cell_problem(contract[key])\n",
          "            why = None\n")),
    ("#156: reason: a cell of it may be empty or hold a newline",
     edit("daw/scripts/daw_tickets.py",
          "            why = cell_problem(reason[key])\n",
          "            why = None\n")),
    ("#156: reason: it may be about nothing in the record",
     edit("daw/scripts/daw_tickets.py",
          "        elif about not in letters and about not in offered:\n",
          "        elif False:\n")),
    ("#156: record: text may follow its tables",
     edit("daw/scripts/daw_tickets.py",
          "    i = _skip_blank(lines, i)\n"
          "    if i < len(lines):\n",
          "    i = _skip_blank(lines, i)\n"
          "    if False:\n")),
    ("#156: record: a row may be short of a cell",
     edit("daw/scripts/daw_tickets.py",
          "        if len(cells) != len(columns) + 2 or cells[0] or cells[-1]:\n",
          "        if False:\n")),
    ("#156: record: the contracts are lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          '    if rec.get("contracts"):\n'
          '        lines += ["", "## C',
          "    if False:\n"
          '        lines += ["", "## C')),
    ("#156: record: the reasons are lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          '    if rec.get("reasons"):\n'
          '        lines += ["", "## R',
          "    if False:\n"
          '        lines += ["", "## R')),
    ("#156: record: a parked part does not say so",
     edit("daw/scripts/daw_tickets.py",
          '    parked = any(p.get("parked") for p in parts)\n',
          "    parked = False\n")),
    ("#156: text: a `|`, a newline or a control character reaches the record",
     edit("daw/scripts/daw_tickets.py",
          '    if "|" in text or not text.isprintable():\n',
          "    if False:\n")),
    ("#156: text: an empty one reaches the record",
     edit("daw/scripts/daw_tickets.py",
          "    if not isinstance(text, str) or not text.strip():\n"
          '        return "is empty"\n',
          "")),
    ("#156: part_of: a registry nobody can name is `no part`",
     edit("daw/scripts/daw_tickets.py",
          "load(root, parent, ref or registry(root)[1])",
          "load(root, parent, ref)")),
    ("#156: part_of: a letter the record does not have is one of its parts",
     edit("daw/scripts/daw_tickets.py",
          "    return None if row is None else (rec, row)\n",
          '    return rec, row or rec["parts"][0]\n')),
    ("#156: part_of: a record by repository has parts by letter",
     edit("daw/scripts/daw_tickets.py",
          "    if not by_part(rec):\n"
          "        return None\n"
          "    row = next(",
          "    if rec is None:\n"
          "        return None\n"
          "    row = next(")),
    ("#156: part_of: a part of a DOC or a TASK is no part",
     edit("daw/scripts/daw_tickets.py",
          'PART_ID = re.compile(r"^((?:FEAT|FIX|DISC|DOC|TASK)-',
          'PART_ID = re.compile(r"^((?:FEAT|FIX|DISC)-')),
    ("#156: part: done by letter asks for the parent's merge",
     edit("daw/scripts/daw_tickets.py",
          '_merged(root, rows[0].get("ticket", ticket), rows[0]["repo"])',
          '_merged(root, ticket, rows[0]["repo"])')),
    ("#156: part: a part is dropped by its letter with its criteria in it",
     edit("daw/scripts/daw_tickets.py",
          '        if by_part(rec) and status.startswith("dropped: "):\n',
          "        if False:\n")),
    ("#156: part: a repository's name moves every part in it",
     edit("daw/scripts/daw_tickets.py",
          '    return part["part"] if "part" in part else part["repo"]\n',
          '    return part["repo"]\n')),
    ("#156: split: the PRD's copy is not in the record's commit",
     edit("daw/scripts/daw_tickets.py",
          "dict(also or {}, **{path: text})",
          "{path: text}")),
    ("#156: split: --check writes the record",
     edit("daw/scripts/daw_tickets.py",
          "        if check:\n"
          "            return new\n",
          "")),
    ("#156: plan: a criterion may be left out",
     edit("daw/scripts/daw_split.py",
          "    if left:\n",
          "    if False:\n")),
    ("#156: plan: a part may take a criterion the PRD does not have",
     edit("daw/scripts/daw_split.py",
          "        if alien:\n",
          "        if False:\n")),
    ("#156: plan: a part may use what no contract offers",
     edit("daw/scripts/daw_split.py",
          "            if name not in offered:\n",
          "            if False:\n")),
    ("#156: plan: a split may have one part",
     edit("daw/scripts/daw_split.py",
          "    if len(parts) < 2:\n",
          "    if not parts:\n")),
    ("#156: plan: the letters may come in any order",
     edit("daw/scripts/daw_split.py",
          "    elif letters != order:\n",
          "    elif False:\n")),
    ("#156: plan: there may be more parts than letters",
     edit("daw/scripts/daw_split.py",
          "    if len(parts) > len(LETTERS):\n",
          "    if False:\n")),
    ("#156: plan: a part may be over the ceiling with no reason",
     edit("daw/scripts/daw_split.py",
          '        if len(p["criteria"]) > limit and "reason" not in p:\n',
          "        if False:\n")),
    ("#156: plan: a part over the ceiling is refused with its reason too",
     edit("daw/scripts/daw_split.py",
          '        if len(p["criteria"]) > limit and "reason" not in p:\n',
          '        if len(p["criteria"]) > limit:\n')),
    ("#156: plan: the organization's ceiling is not read",
     edit("daw/scripts/daw_split.py",
          '    return (daw_tickets.effective_config(root, "split").get("split") or {}).get("criteria", 7)\n',
          "    return 7\n")),
    ("#156: plan: a key nobody knows is passed over",
     edit("daw/scripts/daw_split.py",
          "        if key not in keys and key not in optional:\n",
          "        if False:\n")),
    ("#156: plan: a missing key is not named",
     edit("daw/scripts/daw_split.py",
          "        if key not in data:\n"
          '            raise Failed("%s has no `%s`" % (at, key))\n',
          "        if key not in data:\n"
          "            continue\n")),
    ("#156: plan: of a key written twice the last one counts",
     edit("daw/scripts/daw_split.py",
          "        if key in out:\n"
          '            raise Failed("the plan writes',
          "        if False:\n"
          '            raise Failed("the plan writes')),
    ("#156: plan: a list may be a text",
     edit("daw/scripts/daw_split.py",
          "        elif not isinstance(value, list):\n",
          "        elif False:\n")),
    ("#156: plan: one outside the checkout is pushed",
     edit("daw/scripts/daw_split.py",
          "    if not daw_tickets.inside_checkout(path_root, path):\n",
          "    if False:\n")),
    ("#156: plan: one the repository keeps unpublished is pushed",
     edit("daw/scripts/daw_split.py",
          "    why = daw_tickets.unpublished(path_root, path)\n",
          "    why = None\n")),
    ("#156: plan: one of any size is read",
     edit("daw/scripts/daw_split.py",
          'daw_tickets.read_text(path, "--from", MAX_PLAN)',
          'daw_tickets.read_text(path, "--from", 1 << 40)')),
    ("#156: plan: the first part is active even when it waits on another",
     edit("daw/scripts/daw_split.py",
          'next((p["part"] for p in plan["parts"] if not p["depends"]), None)',
          'plan["parts"][0]["part"]')),
    ("#156: flag: --part is passed over",
     edit("daw/scripts/daw_split.py",
          "        if by_repo:\n",
          "        if False:\n")),
    ("#156: prd: a PRD behind a symlink is copied",
     edit("daw/scripts/daw_split.py",
          "        if os.path.realpath(source) != os.path.join(\n"
          '                os.path.realpath(root), "docs", "daw", "prd", "prd-%s.md" % ticket):\n',
          "        if False:\n")),
    ("#156: prd: one with no criterion is split",
     edit("daw/scripts/daw_split.py",
          '    if not what["AC"]:\n',
          "    if False:\n")),
    ("#156: prd: a copy that says other criteria is written",
     edit("daw/scripts/daw_split.py",
          '    if set(criteria) != {c["id"] for c in what["AC"]}:\n',
          "    if False:\n")),
    ("#156: prd: a criterion's text is its first line",
     edit("daw/scripts/daw_split.py",
          "        elif current:\n"
          "            out[current].append(line)\n"
          "    return OrderedDict",
          "        elif False:\n"
          "            out[current].append(line)\n"
          "    return OrderedDict")),
    ("#156: how: a run says it was approved",
     edit("daw/scripts/daw_split.py",
          "    if daw_state.run_scope():\n"
          '        return "headless"\n',
          "")),
    ("#156: how: another ticket's autonomy is this one's",
     edit("daw/scripts/daw_split.py",
          '    if state.get("ticket") == ticket:\n',
          "    if True:\n")),
    ("#156: how: the record's autonomy is not read",
     edit("daw/scripts/daw_split.py",
          '    modes = [rec.get("autonomy")]\n',
          "    modes = []\n")),
    ("#156: how: a state nobody can read is a person's approval",
     edit("daw/scripts/daw_split.py",
          '        raise Failed("how the split was approved is not known: %s" % why)\n',
          "        state = {}\n")),
    ("#156: run: one splits another ticket",
     edit("daw/scripts/daw_split.py",
          "    if scope and scope[0] != ticket:\n",
          "    if False:\n")),
    ("#156: run: a block's run splits its ticket",
     edit("daw/scripts/daw_split.py",
          '    why = daw_state.run_block_reason("a split")\n',
          "    why = None\n")),
    ("#156: notes: a criterion the copy lacks is not named",
     edit("daw/scripts/daw_split.py",
          "    if gone:\n",
          "    if False:\n")),
    ("#156: notes: a part is shown the contracts of others",
     edit("daw/scripts/daw_split.py",
          '              if row["part"] == c["owner"] or row["part"] in c["used"]]\n',
          "              ]\n")),
    ("#156: notes: what the copy holds can drive the terminal",
     edit("daw/scripts/daw_split.py",
          '"".join(c if c.isprintable() or c in "\\n\\t" else "?" for c in texts[name])',
          "texts[name]")),
    ("#156: next: the forge is asked for the parent's merge",
     edit("daw/scripts/family_next.py",
          'forge.merged_pr_for(r["slug"], r["ticket"], cwd=root, why=why)',
          'forge.merged_pr_for(r["slug"], ticket, cwd=root, why=why)')),
    ("#156: next: a forge that does not answer is no merge",
     edit("daw/scripts/family_next.py",
          "            return 2\n"
          '        merged[r["repo"]] = pr\n',
          "            pr = None\n"
          '        merged[r["repo"]] = pr\n')),
    ("#156: next: a dropped part is asked about",
     edit("daw/scripts/family_next.py",
          "        if daw_tickets.is_dropped(part):\n",
          "        if False:\n")),
    ("#156: next: two parts of one repository share its checkout",
     edit("daw/scripts/family_next.py",
          "    if not apart:\n",
          "    if True:\n")),
    ("#156: next: two parts of two repositories have a worktree each",
     edit("daw/scripts/family_next.py",
          "clones.count(clone) > 1)",
          "len(able) > 1)")),
    ("#156: next: a part's ID names no walk",
     edit("daw/scripts/family_next.py",
          "    return (found[0] if found else rec), note\n",
          "    return rec, note\n")),
    ("#156: blocked: a part waits on nothing",
     edit("daw/scripts/daw_blockers.py",
          '            for dep in rec["parts"] if dep["part"] in row["depends"]], parent["notes'
          '"])\n',
          '            for dep in rec["parts"] if False], parent["notes"])\n')),
    ("#156: blocked: a part's wait is over by the parent's merge",
     edit("daw/scripts/daw_blockers.py",
          'self._merge(dep["ticket"], dep["repo"])',
          'self._merge(dep["ticket"][:-1], dep["repo"])')),
    ("#156: blocked: a part's wait nobody can judge is a wait",
     edit("daw/scripts/daw_blockers.py",
          "BLOCKED if merged is False else UNKNOWN, why)",
          "BLOCKED, why)")),
    ("#156: blocked: a part does not wait on what its parent waits on",
     edit("daw/scripts/daw_blockers.py",
          'return _verdict(ticket, parent["blockers"] + [',
          "return _verdict(ticket, [")),
    ("#156: blocked: a part that waits on a dropped one goes on",
     edit("daw/scripts/daw_blockers.py",
          "        if daw_tickets.is_dropped(dep):\n"
          "            return _said(DROPPED,",
          "        if daw_tickets.is_dropped(dep):\n"
          "            return _said(CLEAR,")),
    ("#156: blocked: a part of a record nobody can read waits on nothing",
     edit("daw/scripts/daw_blockers.py",
          "        if born in self.broken:\n",
          "        if ticket in self.broken:\n")),
    ("#156: blocked: a ticket waits on the parent's branch and not on its parts'",
     edit("daw/scripts/daw_blockers.py",
          'self._closed(part.get("ticket", by), part["repo"])',
          'self._closed(by, part["repo"])')),
    ("#156: blocked: a ticket waits on the parent's merge and not on its parts'",
     edit("daw/scripts/daw_blockers.py",
          'self._merge(part.get("ticket", by), part["repo"])',
          'self._merge(by, part["repo"])')),
    ("#156: blocked: under issue the parent's closed issue ends its parts",
     edit("daw/scripts/daw_blockers.py",
          "        if daw_tickets.by_part(self.records[by]):\n",
          "        if False:\n")),
    ("#156: classify: a part is no ticket",
     edit("daw/scripts/validate-transition.py",
          "    if part:\n"
          "        return _part_refused(ticket, part, new_state)\n",
          "")),
    ("#156: classify: a part that is over starts again",
     edit("daw/scripts/validate-transition.py",
          '    if row["status"] not in daw_tickets.OPEN:\n',
          "    if False:\n")),
    ("#156: classify: a part takes another tier or autonomy",
     edit("daw/scripts/validate-transition.py",
          "        if its != here:\n",
          "        if False:\n")),
    ("#156: classify: the helper does not fill what the parent's record says",
     edit("daw/scripts/transition.py",
          "            setattr(args, name, its.get(name))\n",
          "            pass\n")),
    ("#156: classify: the helper writes the parent's title over the one it was given",
     edit("daw/scripts/transition.py",
          "        if getattr(args, name) is None and old_state.get(name) is None:\n",
          "        if True:\n")),
    ("#156: parent: it moves while a part is open",
     edit("daw/scripts/validate-transition.py",
          "    if still:\n"
          '        return ("%s is split by part, and',
          "    if False:\n"
          '        return ("%s is split by part, and')),
    ("#156: parent: its pause is refused",
     edit("daw/scripts/validate-transition.py",
          "    if src == dst or (dst == IDLE and _is_pause(entry)):\n",
          "    if src == dst:\n")),
    ("#156: parent: an edge stamped with a part's ID moves it",
     edit("daw/scripts/validate-transition.py",
          '    if kind == "classify":\n'
          '        ticket = new_state.get("ticket")\n',
          '    ticket = entry.get("ticket")\n')),
    ("#156: parent: another clone classifies it again",
     edit("daw/scripts/validate-transition.py",
          '    if kind == "classify":\n'
          '        ticket = new_state.get("ticket")\n',
          "")),
    ("#156: parent: once its parts are over it takes their code",
     edit("daw/scripts/validate-transition.py",
          '    if to in (None, "PLAN", "CODE"):\n',
          "    if False:\n")),
    ("#156: parent: a registry nobody could ask lets it move",
     edit("daw/scripts/validate-transition.py",
          '        return ("whether %s is split by part is not known, so it does not move: %s"\n'
          "                % (ticket, why))\n",
          "        return why and None\n")),
    ("#156: parent: the hook does not hold it",
     edit("daw/scripts/validate-transition.py",
          "            reason = split_parent_held(root, old_state, new_state, state_path)\n",
          "            reason = None\n")),
    ("#156: parent: the helper does not hold it",
     edit("daw/scripts/transition.py",
          "    _reason = vt.split_parent_held(daw_state.root_of(args.state), old_state, new_sta"
          "te, args.state)\n",
          "    _reason = None\n")),
    ("#156: parent: a run starts on it",
     edit("daw/scripts/daw_run.py",
          "    if parent:\n"
          "        raise Refused(parent)\n",
          "")),
    ("#156: list: a part has the parent's ID and phase",
     edit("daw/scripts/daw_list.py",
          '    ticket = part.get("ticket", ticket)            # a part of a split is its own ti'
          "cket (#156)\n",
          "")),
    ("#156: list: a finished part is asked about until they all are",
     edit("daw/scripts/daw_list.py",
          '        parts = [part[1]] if part else records[row["id"]].get("parts") or []\n',
          '        parts = part[0]["parts"] if part else records[row["id"]].get("parts") or []\n')),
    ("#156: park: a part's park marks no row",
     edit("daw/scripts/daw_tickets.py",
          "                rec, row = part_of(root, ticket, ref) or (None, None)\n",
          "                pass\n")),
    ("#156: park: the parent's park marks the first part of its repository",
     edit("daw/scripts/daw_tickets.py",
          "            if by_part(rec) and row is None:\n",
          "            if False:\n")),
    ("#156: prd: a part's criteria are counted from AC-01",
     edit("daw/scripts/validate_prd.py",
          '    return found and ("the record of',
          '    return None and ("the record of')),
    ("#156: prd: a part may leave a criterion of its row out",
     edit("daw/scripts/validate_prd.py",
          '    return (["missing " + ", ".join("AC-%02d" % n for n in lost)] if lost else []) +'
          " [\n",
          "    return [\n")),
    ("#156: prd: a part may take a criterion of another",
     edit("daw/scripts/validate_prd.py",
          "for n in sorted(set(nums) - want)]\n",
          "for n in []]\n")),
    ("#156: prd: a part whose record cannot be read passes",
     edit("daw/scripts/validate_prd.py",
          '        fail("F-PRD-05", "which criteria %s takes is not known: %s" % (ticket, why))'
          "\n",
          "")),
    ("#156: prd: the letter of a part's change is a capital",
     edit("daw/scripts/daw_change.py",
          "    return m.group(1).upper() + m.group(2) if m else None\n",
          "    return (m.group(1) + m.group(2)).upper() if m else None\n")),
    ("#156: verify: a part's branch is judged as no family",
     edit("daw/scripts/daw_verify.py",
          "        _check_before(run, root, ticket, *part)\n",
          '        run.add("V6-family", PASS, ticket)\n')),
    ("#156: verify: a part done is judged by the parent's merge",
     edit("daw/scripts/daw_verify.py",
          '_check_merge(run, root, p["repo"], p.get("ticket", ticket), p.get("ticket", p["repo"'
          "]),",
          '_check_merge(run, root, p["repo"], ticket, p.get("ticket", p["repo"]),')),
    ("#156: verify: the parent passes with a part open",
     edit("daw/scripts/daw_verify.py",
          "    if still:\n",
          "    if False:\n")),
    ("#156: verify: the receipts are computed again before the registry is fetched",
     edit("daw/scripts/daw_verify.py",
          "    registry = _registry(root)\n"
          "    receipts = []\n",
          "    registry = None\n"
          "    receipts = []\n")),
    ("#156: verify: no contract's test is looked for",
     edit("daw/scripts/daw_verify.py",
          "    _check_contracts(run, root, ticket)\n"
          "    _check_screen(run, root, ticket, state)\n",
          "    _check_screen(run, root, ticket, state)\n")),
    ("#156: verify: a contract's test that is not there passes",
     edit("daw/scripts/daw_tests.py",
          '    if not names_test(text, test):\n        return MISSING, "is not there"\n',
          "")),
    ("#156: verify: a contract's test that is skipped passes",
     edit("daw/scripts/daw_tests.py",
          "    if runs and not any(runs):\n",
          "    if False:\n")),
    ("#156: verify: a contract's test is read outside the checkout",
     edit("daw/scripts/daw_tests.py",
          "    if os.path.commonpath([top, full]) != top:\n",
          "    if False:\n")),
    ("#156: verify: a contract of another repository has its test here",
     edit("daw/scripts/daw_verify.py",
          '        if owner["repo"] != row["repo"]:\n',
          "        if False:\n")),
    ("#156: verify: a contract whose owner has not merged has its test here",
     edit("daw/scripts/daw_verify.py",
          '        elif not (owner is row or owner["status"] == "done" or owner["part"] in row['
          '"depends"]):\n',
          "        elif False:\n")),
    ("#156: drop: a criterion may be left with nobody",
     edit("daw/scripts/daw_split.py",
          "    if left:\n"
          '        raise Failed("the part `%s` takes %s, and each',
          "    if False:\n"
          '        raise Failed("the part `%s` takes %s, and each')),
    ("#156: drop: what is given is not written in the other part",
     edit("daw/scripts/daw_split.py",
          'part["criteria"] + [c for c in to if to[c] == name],',
          'part["criteria"],')),
    ("#156: drop: a person's reason is not written",
     edit("daw/scripts/daw_split.py",
          '    reasons += [{"about": name, "reason": why, "by": who} for name, why in gone.item'
          "s()]\n",
          "")),
    ("#156: drop: a criterion may have two destinations",
     edit("daw/scripts/daw_split.py",
          "            if name in to or name in gone:\n",
          "            if False:\n")),
    ("#156: drop: another part's criterion may be given",
     edit("daw/scripts/daw_split.py",
          "    if alien:\n"
          '        raise Failed("%s, which the part',
          "    if False:\n"
          '        raise Failed("%s, which the part')),
    ("#156: drop: a criterion may go to what is no other open part",
     edit("daw/scripts/daw_split.py",
          "        if other not in able:\n",
          "        if False:\n")),
    ("#156: drop: a criterion may go to a part that is over",
     edit("daw/scripts/daw_split.py",
          '    able = [p["part"] for p in daw_tickets.open_parts(rec) if p["part"] != letter]\n',
          '    able = [p["part"] for p in rec["parts"] if p["part"] != letter]\n')),
    ("#156: drop: a reason may be empty or hold a `|`",
     edit("daw/scripts/daw_split.py",
          '                _text(rest, "the reason of %s" % name)\n',
          "                pass\n")),
    ("#156: drop: a part goes over the ceiling with no reason",
     edit("daw/scripts/daw_split.py",
          "    if over and not reason:\n",
          "    if False:\n")),
    ("#156: drop: a part that has its reason is asked for another",
     edit("daw/scripts/daw_split.py",
          "> limit and name not in said:\n",
          "> limit:\n")),
    ("#156: drop: a reason nobody needs is passed over",
     edit("daw/scripts/daw_split.py",
          "    if reason and not over:\n",
          "    if False:\n")),
    ("#156: drop: the organization's ceiling is not read",
     edit("daw/scripts/daw_split.py",
          "    limit, who, seen = ceiling(root),",
          "    limit, who, seen = 7,")),
    ("#156: drop: a run drops a criterion",
     edit("daw/scripts/daw_split.py",
          "    if away and daw_state.run_scope():\n",
          "    if False:\n")),
    ("#156: drop: a run gives no criterion away",
     edit("daw/scripts/daw_split.py",
          "    if away and daw_state.run_scope():\n",
          "    if daw_state.run_scope():\n")),
    ("#156: drop: a contract an open part uses is left with no owner",
     edit("daw/scripts/daw_split.py",
          "        if users:\n"
          '            raise Failed("the part `%s` owns',
          "        if False:\n"
          '            raise Failed("the part `%s` owns')),
    ("#156: drop: a contract only parts that are over use holds its owner",
     edit("daw/scripts/daw_split.py",
          '[u for u in contract["used"] if u in able]',
          '[u for u in contract["used"] if u != letter]')),
    ("#156: drop: the reasons of a contract that went are left behind",
     edit("daw/scripts/daw_split.py",
          'if r["about"] in rows or r["about"] not in lost]',
          "if True]")),
    ("#156: drop: what waited on the part waits for a merge that never comes",
     edit("daw/scripts/daw_split.py",
          '            if letter in part["depends"]:\n',
          "            if False:\n")),
    ("#156: drop: what waited on the part does not wait on who took its criteria",
     edit("daw/scripts/daw_split.py",
          'and (d in part["depends"] or d in takers)]',
          'and d in part["depends"]]')),
    ("#156: drop: its flags are passed over with another status",
     edit("daw/scripts/daw_split.py",
          "        if flags and not drops:\n",
          "        if False:\n")),
    ("#156: contract: a run corrects one",
     edit("daw/scripts/daw_split.py",
          "    if daw_state.run_scope():\n"
          '        raise Failed("this is a run, and a contract',
          "    if False:\n"
          '        raise Failed("this is a run, and a contract')),
    ("#156: contract: one is corrected with no change",
     edit("daw/scripts/daw_split.py",
          "    if not new:\n"
          '        raise Failed("say what changes',
          "    if False:\n"
          '        raise Failed("say what changes')),
    ("#156: contract: one is corrected with no reason",
     edit("daw/scripts/daw_split.py",
          "    if reason is None:\n"
          '        raise Failed("say why with --reason: the other parts read it")\n',
          '    reason = reason or "no reason"\n')),
    ("#156: contract: its new owner may be over",
     edit("daw/scripts/daw_split.py",
          '        if "owner" in new and new["owner"] not in able:\n',
          "        if False:\n")),
    ("#156: contract: the same correction is written again",
     edit("daw/scripts/daw_split.py",
          "        if all(old[key] == value for key, value in new.items()):\n",
          "        if False:\n")),
    ("#156: contract: why it was corrected is not written",
     edit("daw/scripts/daw_split.py",
          '                    reasons=(rec.get("reasons") or []) + [\n'
          '                        {"about": name, "reason": reason, "by": who}])\n',
          '                    reasons=rec.get("reasons") or [])\n')),
    ("#156: contract: a part that is over is not told apart",
     edit("daw/scripts/daw_split.py",
          '"" if over in\n'
          "                                       daw_tickets.OPEN else",
          '"" if over else')),
    ("#156: drop: a contract's name runs in the command that is copied",
     edit("daw/scripts/daw_split.py",
          'shlex.quote(contract["name"])',
          '"%s" % contract["name"]')),
    ("#156: config: the ceiling with no config is another",
     edit("daw/config.schema.json",
          '          "minimum": 1,\n'
          '          "default": 7,\n',
          '          "minimum": 1,\n'
          '          "default": 9,\n')),
    # #156, P3 (#267): DEFINE decides the size of a ticket once. One fault for each rule of the
    # two lines of the Impact, the limits, the validator, the gate, `--keep`, the box, the rules,
    # the run and the pause, killed by tests/test_split_define.py.
    ("#156: scope: two lines of one name are read as one",
     edit("daw/scripts/daw_change.py",
          '        if name in found:\n',
          '        if False:\n')),
    ("#156: scope: a module named twice is two",
     edit("daw/scripts/daw_change.py",
          '            if name.casefold() in seen:\n',
          '            if False:\n')),
    ("#156: scope: the template's line says a module",
     edit("daw/scripts/daw_change.py",
          '        if not any(c.isalnum() for c in _PLACEHOLDER.sub("", value)):\n',
          '        if False:\n')),
    ("#156: scope: an empty name is a module",
     edit("daw/scripts/daw_change.py",
          '            if not any(c.isalnum() for c in _PLACEHOLDER.sub("", name)):\n',
          '            if False:\n')),
    ("#156: scope: a line that goes on is cut where it breaks",
     edit("daw/scripts/daw_change.py",
          '        if after.strip() and not (bullet and len(bullet.group(1)) <= len(m.group(1))):\n',
          '        if False:\n')),
    ("#156: scope: a line in a code fence says the modules",
     edit("daw/scripts/daw_change.py",
          '    for n, (ln, code) in enumerate(zip(lines, fenced(lines))):\n'
          '        if code:\n',
          '    for n, (ln, code) in enumerate(zip(lines, fenced(lines))):\n'
          '        if False:\n')),
    ("#156: scope: a line of any section says the modules",
     edit("daw/scripts/daw_change.py",
          '            inside = ln.strip().lstrip("#").strip().lower().startswith("impact")\n',
          '            inside = True\n')),
    ("#156: size: the limits are not those of the ticket's config",
     edit("daw/scripts/daw_split.py",
          '        said = (daw_config.load(root) or {}).get("split") or {}\n',
          '        said = {}\n')),
    ("#156: size: limits nobody can read are the defaults",
     edit("daw/scripts/daw_split.py",
          '    except (daw_config.Invalid, OSError, ValueError, ask.CouldNotAsk) as why:\n'
          '        raise Failed("the limits of',
          '    except (daw_config.Invalid, OSError, ValueError, ask.CouldNotAsk) as why:\n'
          '        return {"criteria": 7, "modules": 3}\n'
          '        raise Failed("the limits of')),
    ("#156: size: as many criteria as the limit are over it",
     edit("daw/scripts/daw_split.py",
          '    if criteria > limit["criteria"]:\n',
          '    if criteria >= limit["criteria"]:\n')),
    ("#156: size: as many modules as the limit are over it",
     edit("daw/scripts/daw_split.py",
          '    if len(modules or ()) > limit["modules"]:\n',
          '    if len(modules or ()) >= limit["modules"]:\n')),
    ("#156: size: no number of modules is over the limit",
     edit("daw/scripts/daw_split.py",
          '    if len(modules or ()) > limit["modules"]:\n',
          '    if False:\n')),
    ("#156: size: a ticket no registry gave is asked",
     edit("daw/scripts/daw_split.py",
          '    return bool(daw_tickets._ID.match(ticket or "") and isinstance(state, dict)\n',
          '    return bool(isinstance(state, dict)\n')),
    ("#156: size: a ticket of a PRD in one file is asked",
     edit("daw/scripts/daw_split.py",
          '                and state.get("what") == daw_receipt.WHAT_OPENSPEC\n',
          '')),
    ("#156: size: a fix is asked",
     edit("daw/scripts/daw_split.py",
          '                and daw_receipt.rules_tier(state.get("tier")) == "FEATURE")\n',
          '                )\n')),
    ("#156: size: a DOC or a TASK is not asked",
     edit("daw/scripts/daw_split.py",
          '                and daw_receipt.rules_tier(state.get("tier")) == "FEATURE")\n',
          '                and state.get("tier") == "FEATURE")\n')),
    ("#156: config: how many modules with no config is another",
     edit("daw/config.schema.json",
          '          "default": 3,\n'
          '          "x-daw-levels": ["organization"],\n'
          '          "x-daw-merge": "fixed"\n'
          '        }\n'
          '      }\n'
          '    },\n'
          '    "limits"',
          '          "default": 4,\n'
          '          "x-daw-levels": ["organization"],\n'
          '          "x-daw-merge": "fixed"\n'
          '        }\n'
          '      }\n'
          '    },\n'
          '    "limits"')),
    ("#156: prd: a change in DEFINE says no modules and passes",
     edit("daw/scripts/validate_prd.py",
          '    elif unsaid and tier == "FEATURE" and _in_define(root, ticket):\n',
          '    elif False:\n')),
    ("#156: prd: the change of a fix owes its modules",
     edit("daw/scripts/validate_prd.py",
          '    elif unsaid and tier == "FEATURE" and _in_define(root, ticket):\n',
          '    elif unsaid and (tier != "FEATURE" or _in_define(root, ticket)):\n')),
    ("#156: prd: a ticket past DEFINE is asked for its modules",
     edit("daw/scripts/validate_prd.py",
          '    return state.get("ticket") == ticket and state.get("phase") == "DEFINE"\n',
          '    return state.get("ticket") == ticket\n')),
    ("#156: prd: a state nobody can read is past DEFINE",
     edit("daw/scripts/validate_prd.py",
          '    except (OSError, ValueError, ask.CouldNotAsk):\n'
          '        return True\n',
          '    except (OSError, ValueError, ask.CouldNotAsk):\n'
          '        return False\n')),
    ("#156: prd: the warning takes a line nobody gave for a person's",
     edit("daw/scripts/validate_prd.py",
          '    elif kept and daw_split.kept_by_person(root, ticket, kept):\n',
          '    elif kept:\n')),
    ("#156: prd: the warning does not show the person's reason",
     edit("daw/scripts/validate_prd.py",
          '        end = "a person keeps the ticket whole: %s" % kept\n',
          '        end = "a person keeps the ticket whole"\n')),
    ("#156: prd: the warning asks a part for a split",
     edit("daw/scripts/validate_prd.py",
          '    if part:\n'
          '        end =',
          '    if False:\n'
          '        end =')),
    ("#156: gate: the helper does not hold the size",
     edit("daw/scripts/transition.py",
          '        _reason = _reason or vt.scope_undecided(_root, old_state, new_state)\n',
          '')),
    ("#156: gate: the hook does not hold the size",
     edit("daw/scripts/validate-transition.py",
          '            reason = scope_undecided(root, old_state, new_state)\n',
          '            reason = None\n')),
    ("#156: gate: an edge that passes `define` is asked for the size",
     edit("daw/scripts/validate-transition.py",
          '("DEFINE", "PLAN") or "define" in _passing(entry)\n',
          '("DEFINE", "PLAN")\n')),
    ("#156: gate: an edge that does not claim `define` is asked for the size",
     edit("daw/scripts/validate-transition.py",
          '            or (new_state.get("gates") or {}).get("define") is not True):\n',
          '            ):\n')),
    ("#156: gate: a size nobody knows is under the limits",
     edit("daw/scripts/validate-transition.py",
          '    except split.Failed as why:\n'
          '        return ("the size of',
          '    except split.Failed as why:\n'
          '        return why and None\n'
          '        return ("the size of')),
    ("#156: gate: a reason written by hand keeps the ticket whole",
     edit("daw/scripts/validate-transition.py",
          '(size["kept"] and split.kept_by_person(root, ticket, size["kept"]))',
          'size["kept"]')),
    ("#156: gate: a run is told it may keep the ticket whole",
     edit("daw/scripts/validate-transition.py",
          '    if not daw_state.run_scope():\n'
          '        way +=',
          '    if True:\n'
          '        way +=')),
    ("#156: keep: any record of the journal witnesses any reason",
     edit("daw/scripts/daw_split.py",
          '    return any(rec.get("record") == KEPT and rec.get("digest") == _digest(reason)\n',
          '    return any(rec.get("record") == KEPT\n')),
    ("#156: keep: a run keeps the ticket whole",
     edit("daw/scripts/daw_split.py",
          '    if daw_state.run_scope():\n'
          '        raise Failed("this is a run, and to keep',
          '    if False:\n'
          '        raise Failed("this is a run, and to keep')),
    ("#156: keep: a part is told that it is no ticket",
     edit("daw/scripts/daw_split.py",
          '    if daw_tickets.PART_ID.match(ticket or ""):\n'
          '        raise Failed("%s is a part',
          '    if False:\n'
          '        raise Failed("%s is a part')),
    ("#156: keep: a reason is empty or writes a line of its own",
     edit("daw/scripts/daw_split.py",
          '    reason = _text(reason, "the reason of --keep")\n',
          '    reason = reason.strip()\n')),
    ("#156: keep: a ticket past DEFINE is kept whole",
     edit("daw/scripts/daw_split.py",
          '    if state.get("phase") != "DEFINE":\n',
          '    if not state:\n')),
    ("#156: keep: a ticket whose size is not asked is kept whole",
     edit("daw/scripts/daw_split.py",
          '    if not sized(ticket, state):\n'
          '        raise',
          '    if False:\n'
          '        raise')),
    ("#156: keep: a split ticket is kept whole",
     edit("daw/scripts/daw_split.py",
          '    if daw_tickets.is_split(daw_tickets.load(root, ticket)):\n'
          '        raise',
          '    if False:\n'
          '        raise')),
    ("#156: keep: a ticket under both limits is kept whole",
     edit("daw/scripts/daw_split.py",
          '    if not size["over"]:\n',
          '    if False:\n')),
    ("#156: keep: a proposal is written through a symlink",
     edit("daw/scripts/daw_split.py",
          '    if os.path.realpath(path) != os.path.join(os.path.realpath(root), *size["path"].sp'
          'lit("/")):\n',
          '    if False:\n')),
    ("#156: keep: it goes with a plan or a check",
     edit("daw/scripts/daw_split.py",
          '            if plan_path or check:\n',
          '            if False:\n')),
    ("#156: keep: a second reason is written beside the first",
     edit("daw/scripts/daw_split.py",
          '    if "kept" in at:\n',
          '    if False:\n')),
    ("#156: keep: the proposal stays changed when the journal cannot be written",
     edit("daw/scripts/daw_split.py",
          '        _replaced(root, path, before)\n',
          '')),
    ("#156: keep: nobody is told to validate the change again",
     edit("daw/scripts/daw_split.py",
          'Run `python3 .daw/scripts/validate_prd.py %s "\n'
          '                      "--tier %s` again before PLAN: its receipt sealed the text before.',
          'It is %s, "\n'
          '                      "a %s.')),
    ("#156: box: the limits passed are not shown",
     edit("daw/scripts/daw_split.py",
          '           "Limits passed: %s" % passed]\n',
          '           ]\n')),
    ("#156: box: nobody is told that the modules are not said",
     edit("daw/scripts/daw_split.py",
          '"" if modules else\n'
          '                     " (its PRD does not say which modules it touches)")',
          '"")')),
    ("#156: box: the pause to take is not printed",
     edit("daw/scripts/daw_split.py",
          '--action \\"pause: split into "\n',
          '--action \\"pause: "\n')),
    ("#156: rules: the size has a box and a question of its own",
     edit("daw/rules/define.instructions.md",
          '### Split Protocol\n',
          '```\n'
          '┌──┐\n'
          '│  DEFINE — Scope Check\n'
          '│  Do you want to split it, or keep it as is?\n'
          '└──┘\n'
          '```\n'
          '\n'
          '### Split Protocol\n')),
    ("#156: rules: the box over a limit asks twice",
     edit("daw/rules/define.instructions.md",
          '│  → Do you approve this PRD, split this way? You can      │',
          '│  → Do you approve this PRD? Do you approve its split?    │')),
    ("#156: run: nobody tells DEFINE to split alone",
     edit("daw/scripts/daw_run.py",
          '        note = split_note(ticket, phase, _state(wt, ticket), session)\n',
          '        note = ""\n')),
    ("#156: run: a part or a fix is told to split",
     edit("daw/scripts/daw_run.py",
          '    if phase != "DEFINE" or not daw_split.sized(ticket, state):\n',
          '    if phase != "DEFINE":\n')),
    ("#156: run: every phase is told to split",
     edit("daw/scripts/daw_run.py",
          '    if phase != "DEFINE" or not daw_split.sized(ticket, state):\n',
          '    if not daw_split.sized(ticket, state):\n')),
    ("#156: run: a ticket that was split is closed",
     edit("daw/scripts/daw_run.py",
          '    if not daw_tickets.by_part(rec):\n'
          '        return "%s is closed',
          '    if True:\n'
          '        return "%s is closed')),
    ("#156: run: a record nobody can read is a closed ticket's",
     edit("daw/scripts/daw_run.py",
          '        return ("%s is in IDLE; the run ends. Whether',
          '        return "%s is closed; the run ends." % ticket\n'
          '        return ("%s is in IDLE; the run ends. Whether')),
    ("#156: run: the split ticket's state is gone before the run reads it",
     edit("daw/scripts/transition.py",
          '        if step == "done" and pausing and not splits_alone:\n',
          '        if step == "done" and pausing:\n')),
    ("#156: pause: one that announces a split nobody wrote is taken",
     edit("daw/scripts/validate-transition.py",
          '    if _SPLIT_PAUSE.match(action) and old_state.get("what") == "openspec":\n',
          '    if False:\n')),
    ("#156: pause: a ticket of a PRD in one file is asked for its record",
     edit("daw/scripts/validate-transition.py",
          '    if _SPLIT_PAUSE.match(action) and old_state.get("what") == "openspec":\n',
          '    if _SPLIT_PAUSE.match(action):\n')),
    ("#156: pause: an ID no registry gave is asked for its record",
     edit("daw/scripts/validate-transition.py",
          '    if not daw_tickets._ID.match(ticket or ""):\n'
          '        return None\n'
          '    try:\n'
          '        if _split_recorded(root, ticket):\n'
          '            return None\n'
          '    except daw_tickets.Failed',
          '    try:\n'
          '        if _split_recorded(root, ticket):\n'
          '            return None\n'
          '    except daw_tickets.Failed')),
    ("#156: pause: a registry nobody could ask has the split",
     edit("daw/scripts/validate-transition.py",
          '        return ("the pause says that %s is split, and whether',
          '        return None\n'
          '        return ("the pause says that %s is split, and whether')),
    # #157: a split ticket's PRD is looked at with its parts together (P1, #279). One fault
    # for each question of `daw whole`, each rule of `## Whole` and `Closed`, and each way an
    # unanswered question could read as an answer (tests/test_split_whole.py, tests/test_forge.py).
    ("#157: merges: one page is every merge",
     edit("daw/scripts/forge.py",
          "_gh_pages(ticket):      # both",
          "_gh_pages(ticket)[:1]:  # both")),
    ("#157: merges: one with no commit is left out",
     edit("daw/scripts/forge.py",
          "            return _say(why, \"%s named no merge commit of the merged pull request #%s.\"\n"
          "                        % (cli, number))\n",
          "            continue\n")),
    ("#157: merges: a page gh could not give has none",
     edit("daw/scripts/forge.py",
          "cwd, why, \",mergeCommit\")\n"
          "        if prs is NO_VERDICT:\n"
          "            return NO_VERDICT\n",
          "cwd, why, \",mergeCommit\")\n"
          "        if prs is NO_VERDICT:\n"
          "            continue\n")),
    ("#157: merges: of a wrong shape az answers, the rest is every merge",
     edit("daw/scripts/forge.py",
          "        if number is NO_VERDICT:\n"
          "            return NO_VERDICT\n",
          "        if number is NO_VERDICT:\n"
          "            break\n")),
    ("#157: merges: a pull request that was closed is a merge",
     edit("daw/scripts/forge.py",
          "if str(pr.get(\"state\") or \"\").upper() == \"MERGED\"\n",
          "if True\n")),
    ("#157: test: a file nobody could read does not have it",
     edit("daw/scripts/daw_tests.py",
          "        return UNREAD, \"could",
          "        return MISSING, \"could")),
    ("#157: verify: a contract's test nobody could read fails",
     edit("daw/scripts/daw_verify.py",
          ", daw_tests.UNREAD: NO_VERDICT}",
          "}")),
    ("#157: record: one by repository may be closed",
     edit("daw/scripts/daw_tickets.py",
          "(\"split\", \"Split\"), (\"closed\", \"Closed\"),\n",
          "(\"split\", \"Split\"),\n")),
    ("#157: record: one by repository may have results",
     edit("daw/scripts/daw_tickets.py",
          ",\n"
          "                           (\"whole\", \"## Whole\")):\n",
          "):\n")),
    ("#157: record: closed may be any word",
     edit("daw/scripts/daw_tickets.py",
          "    if rec.get(\"closed\") is not None and not _STAMP.match(rec[\"closed\"]):\n",
          "    if False:\n")),
    ("#157: record: what is not closed does not say so",
     edit("daw/scripts/daw_tickets.py",
          "    header.setdefault(\"closed\", None)\n",
          "")),
    ("#157: record: closed is lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          "(\"criteria\", \"split\", \"stopped\", \"closed\")",
          "(\"criteria\", \"split\", \"stopped\")")),
    ("#157: record: the results are lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          "    if rec.get(\"whole\"):\n",
          "    if False:\n")),
    ("#157: record: a result's cell may drive the terminal",
     edit("daw/scripts/daw_tickets.py",
          "            why = cell_problem(row[key])\n",
          "            why = None\n")),
    ("#157: record: a result may be of no criterion",
     edit("daw/scripts/daw_tickets.py",
          "        m = _CRITERION.match(row[\"criterion\"])\n"
          "        if row",
          "        m = _CRITERION.match(row[\"criterion\"]) or _CRITERION.match(\"AC-999\")\n"
          "        if row")),
    ("#157: record: a criterion may have two results",
     edit("daw/scripts/daw_tickets.py",
          "        if what in seen:\n",
          "        if False:\n")),
    ("#157: record: a result's test may name none",
     edit("daw/scripts/daw_tickets.py",
          "        if row[\"test\"] != NO_TEST and not all(row[\"test\"].partition(\"::\")[::2]):\n",
          "        if False:\n")),
    ("#157: record: a result may be any word",
     edit("daw/scripts/daw_tickets.py",
          "        if row[\"result\"] not in (MET,) + tuple(NOT_MET + why for why in WHY_NOT):\n",
          "        if False:\n")),
    ("#157: record: a result may be of no repository",
     edit("daw/scripts/daw_tickets.py",
          "        why = slug_problem(row[\"repo\"])\n",
          "        why = None\n")),
    ("#157: record: a result may be of no commit",
     edit("daw/scripts/daw_tickets.py",
          "        if not _COMMIT.match(row[\"commit\"]):\n",
          "        if False:\n")),
    ("#157: record: a result may rest on no merge",
     edit("daw/scripts/daw_tickets.py",
          "        if not any(row[\"merges\"].values()):\n",
          "        if False:\n")),
    ("#157: record: a result may rest on the merge of no part",
     edit("daw/scripts/daw_tickets.py",
          "        for letter in row[\"merges\"]:\n"
          "            if letter not in letters:\n",
          "        for letter in row[\"merges\"]:\n"
          "            if False:\n")),
    ("#157: record: a merge that does not parse is passed over",
     edit("daw/scripts/daw_tickets.py",
          "            raise Invalid(\"%s: `Merges` is a comma list",
          "            continue\n"
          "            raise Invalid(\"%s: `Merges` is a comma list")),
    ("#157: standing: a criterion with no result is no reason",
     edit("daw/scripts/daw_whole.py",
          "        if row is None:\n"
          "            kind",
          "        if row is None:\n"
          "            continue\n"
          "        if row is None:\n"
          "            kind")),
    ("#157: standing: a criterion not met is no reason",
     edit("daw/scripts/daw_whole.py",
          "        elif row[\"result\"] != MET:\n",
          "        elif False:\n")),
    ("#157: standing: another repository answers for a part",
     edit("daw/scripts/daw_whole.py",
          "        row = rows.get((_number(name), repo.lower()))\n",
          "        row = next((r for (n, _), r in rows.items() if n == _number(name)), None)\n")),
    ("#157: standing: a dropped part is still to answer",
     edit("daw/scripts/daw_whole.py",
          "    return [p for p in rec[\"parts\"] if not daw_tickets.is_dropped(p)]\n",
          "    return list(rec[\"parts\"])\n")),
    ("#157: result: a test outside the checkout is run",
     edit("daw/scripts/daw_whole.py",
          "(daw_tests.OUTSIDE, daw_tests.MISSING)",
          "(daw_tests.MISSING,)")),
    ("#157: result: a test that is not there is run",
     edit("daw/scripts/daw_whole.py",
          "(daw_tests.OUTSIDE, daw_tests.MISSING)",
          "(daw_tests.OUTSIDE,)")),
    ("#157: result: a test skipped in its source is run",
     edit("daw/scripts/daw_whole.py",
          "    if what == daw_tests.SKIPPED:\n",
          "    if False:\n")),
    ("#157: result: a test nobody could read is run",
     edit("daw/scripts/daw_whole.py",
          "    if what == daw_tests.UNREAD:\n",
          "    if False:\n")),
    ("#157: result: a command that does not parse is a failure",
     edit("daw/scripts/daw_whole.py",
          "    except (daw_tests.Refused, ValueError, OSError) as exc:\n",
          "    except (daw_tests.Refused, ValueError, OSError) as exc:\n"
          "        return NOT_MET + \"failed\", str(exc)\n")),
    ("#157: result: a command that cannot start is a failure",
     edit("daw/scripts/daw_whole.py",
          "    if \"skipped\" in got:\n",
          "    if \"skipped\" in got:\n"
          "        return NOT_MET + \"failed\", got[\"skipped\"]\n"
          "    if \"skipped\" in got:\n")),
    ("#157: result: a test that did not end failed",
     edit("daw/scripts/daw_whole.py",
          "    if got.get(\"timeout\"):\n",
          "    if False:\n")),
    ("#157: result: a runner that found no test failed",
     edit("daw/scripts/daw_whole.py",
          ", 5: \"nothing ran\"}",
          "}")),
    ("#157: result: an exit 0 hides that nothing ran",
     edit("daw/scripts/daw_whole.py",
          "{0: _nothing_passed(got[\"output\"])",
          "{0: None")),
    ("#157: result: any exit is met",
     edit("daw/scripts/daw_whole.py",
          ".get(got[\"exit_code\"], \"failed\")",
          ".get(got[\"exit_code\"])")),
    ("#157: result: a skip of unittest is met",
     edit("daw/scripts/daw_whole.py",
          "            ran -= min(ran, int(skips.group(1)))\n",
          "")),
    ("#157: result: a go package with no test to run ran one",
     edit("daw/scripts/daw_whole.py",
          "            packages += not _GO_NONE.search(line)\n",
          "            packages += 1\n")),
    ("#157: result: a skip of go is met",
     edit("daw/scripts/daw_whole.py",
          "    if go and set(go) == {\"SKIP\"}:\n",
          "    if False:\n")),
    ("#157: result: a summary in colour is not read",
     edit("daw/scripts/daw_whole.py",
          "        line = _COLOUR.sub(\"\", line[:MAX_LINE]).strip()\n",
          "        line = line[:MAX_LINE].strip()\n")),
    ("#157: result: jest and vitest that found none ran one",
     edit("daw/scripts/daw_whole.py",
          "        elif not _JEST_NONE.match(line):\n",
          "        elif True:\n")),
    ("#157: result: what jest counts in all ran",
     edit("daw/scripts/daw_whole.py",
          "\"pending\", \"total\"}",
          "\"pending\"}")),
    ("#157: result: what pytest left out ran",
     edit("daw/scripts/daw_whole.py",
          "{\"skipped\", \"deselected\", ",
          "{\"skipped\", ")),
    ("#157: result: a summary with one that passed is a skip",
     edit("daw/scripts/daw_whole.py",
          "    if not known or ran:\n",
          "    if not known or (ran and not skipped):\n")),
    ("#157: refused: a part's own ID is no ticket at all",
     edit("daw/scripts/daw_whole.py",
          "    if daw_tickets.PART_ID.match(ticket or \"\"):\n",
          "    if False:\n")),
    ("#157: refused: a record that is not by part is looked at",
     edit("daw/scripts/daw_whole.py",
          "    if not daw_tickets.by_part(rec):\n"
          "        raise",
          "    if False:\n"
          "        raise")),
    ("#157: refused: a ticket with a part open is looked at",
     edit("daw/scripts/daw_whole.py",
          "    if still:\n",
          "    if False:\n")),
    ("#157: refused: a repository's name has to be written alike",
     edit("daw/scripts/daw_whole.py",
          "if p[\"repo\"].lower() == slug.lower()]",
          "if p[\"repo\"] == slug]")),
    ("#157: refused: a checkout that is not the tip is looked at",
     edit("daw/scripts/daw_whole.py",
          "    if head != tip[\"sha\"]:\n",
          "    if False:\n")),
    ("#157: refused: a checkout with edits is looked at",
     edit("daw/scripts/daw_whole.py",
          "    if edited:\n",
          "    if False:\n")),
    ("#157: refused: a file the person's git hides is no edit",
     edit("daw/scripts/daw_whole.py",
          "\"--porcelain\", \"--untracked-files=normal\",\n",
          "\"--porcelain\",\n")),
    ("#157: refused: a part with no merge is looked at",
     edit("daw/scripts/daw_whole.py",
          "        if not got:\n",
          "        if False:\n")),
    ("#157: refused: a part merged into another branch is looked at",
     edit("daw/scripts/daw_whole.py",
          "        _on_the_branch(root, part, merges[part[\"part\"]], branch)\n",
          "        pass\n")),
    ("#157: no verdict: a forge silent on the tip is a refusal",
     edit("daw/scripts/daw_whole.py",
          "    if tip is forge.NO_VERDICT:\n"
          "        raise NoVerdict(",
          "    if tip is forge.NO_VERDICT:\n"
          "        raise Failed(")),
    ("#157: no verdict: a forge silent on a merge is no merge",
     edit("daw/scripts/daw_whole.py",
          "        if got is forge.NO_VERDICT:\n",
          "        got = [] if got is forge.NO_VERDICT else got\n"
          "        if got is forge.NO_VERDICT:\n")),
    ("#157: no verdict: a shallow clone says that a part did not merge",
     edit("daw/scripts/daw_whole.py",
          "\"--is-shallow-repository\").line != \"false\"",
          "\"--is-shallow-repository\").line == \"\"")),
    ("#157: no verdict: a change nobody can read names no test",
     edit("daw/scripts/daw_whole.py",
          "    except (daw_change.ChangeError, OSError, UnicodeDecodeError) as why:\n",
          "    except (daw_change.ChangeError, OSError, UnicodeDecodeError) as why:\n"
          "        return {}\n")),
    ("#157: no verdict: with no test command every test is met",
     edit("daw/scripts/daw_whole.py",
          "    if local is None:\n",
          "    local = local or {\"command\": \"true\"}\n"
          "    if local is None:\n")),
    ("#157: no verdict: of two tests of a criterion the first is its own",
     edit("daw/scripts/daw_whole.py",
          "            if len(tests) > 1:\n",
          "            if False:\n")),
    ("#157: no verdict: a test no cell can hold is run first",
     edit("daw/scripts/daw_whole.py",
          "            if test and daw_tickets.cell_problem(test):\n",
          "            if False:\n")),
    ("#157: no verdict: a Spec nobody can read marks no level",
     edit("daw/scripts/daw_whole.py",
          "        except (OSError, UnicodeDecodeError) as why:\n"
          "            raise NoVerdict(\"%s cannot be read, so the level",
          "        except (OSError, UnicodeDecodeError) as why:\n"
          "            return None\n"
          "            raise NoVerdict(\"%s cannot be read, so the level")),
    ("#157: no verdict: a person git does not know waits for the tests",
     edit("daw/scripts/daw_whole.py",
          "    daw_tickets._author(root)            # before",
          "    pass                                 # before")),
    ("#157: level: every test runs with the command of none",
     edit("daw/scripts/daw_whole.py",
          " for part in marks) if test and levels else ()\n",
          " for part in marks) if False else ()\n")),
    ("#157: level: a test its Spec names alone has none",
     edit("daw/scripts/daw_whole.py",
          "            bare = said[\"test\"] == name and file in files.get(said[\"block\"], ())\n",
          "            bare = False\n")),
    ("#157: level: a fix-plan marks none",
     edit("daw/scripts/daw_whole.py",
          "    for kind in (\"spec-%s.md\", \"fix-%s.md\"):\n",
          "    for kind in (\"spec-%s.md\",):\n")),
    ("#157: run: a criterion that names no test is met",
     edit("daw/scripts/daw_whole.py",
          "            result, tail = NOT_MET + \"missing\", \"its scenario",
          "            result, tail = MET, \"its scenario")),
    ("#157: run: a test two criteria share runs twice",
     edit("daw/scripts/daw_whole.py",
          "            if key not in results:       #",
          "            if True:                     #")),
    ("#157: write: a checkout that moved is written of",
     edit("daw/scripts/daw_whole.py",
          "    if ask.head(root) != commit:\n",
          "    if False:\n")),
    ("#157: write: rows that changed are written over",
     edit("daw/scripts/daw_whole.py",
          "    if not daw_tickets.by_part(now) or _shape(now) != _shape(rec):\n",
          "    if False:\n")),
    ("#157: write: what a part waits on may change under it",
     edit("daw/scripts/daw_whole.py",
          "p[\"criteria\"], p[\"depends\"], p[\"status\"])",
          "p[\"criteria\"], p[\"status\"])")),
    ("#157: write: one another run closed is written over",
     edit("daw/scripts/daw_whole.py",
          "    if now.get(\"closed\"):\n",
          "    if False:\n")),
    ("#157: write: the last repository to check leaves it open",
     edit("daw/scripts/daw_whole.py",
          "        if not standing(new, numbers):\n",
          "        if len(mine) == len(_alive(rec)) and not standing(new, numbers):\n")),
    ("#157: write: it closes with a criterion not met",
     edit("daw/scripts/daw_whole.py",
          "        if not standing(new, numbers):\n",
          "        if True:\n")),
    ("#157: write: the results of another repository are lost",
     edit("daw/scripts/daw_whole.py",
          "        kept = [row for row in now.get(\"whole\") or [] if",
          "        kept = [row for row in [] if")),
    ("#157: write: the result of a criterion nobody has is kept",
     edit("daw/scripts/daw_whole.py",
          "in asked - answered]",
          "not in answered]")),
    ("#157: write: the criteria another part took have two results",
     edit("daw/scripts/daw_whole.py",
          "in asked - answered]",
          "in asked]")),
    ("#157: write: a closed one is looked at again",
     edit("daw/scripts/daw_whole.py",
          "    if rec[\"closed\"]:\n"
          "        return {\"rec\": rec}\n",
          "")),
    ("#157: said: what a test prints drives the terminal",
     edit("daw/scripts/daw_whole.py",
          "c if c.isprintable() or c == \"\\t\" else \"?\" for c in line)",
          "c for c in line)")),
    ("#157: said: a criterion not met exits 0",
     edit("daw/scripts/daw_whole.py",
          "for row, _ in got[\"ran\"]) else 1\n",
          "for row, _ in got[\"ran\"]) else 0\n")),
    # #157, P2 (#280): the close from every repository's results, what makes one old, and who
    # says that a split ticket is merged and not checked yet.
    ("#157: standing: a result from before a later merge stands",
     edit("daw/scripts/daw_whole.py",
          "        elif later:\n",
          "        elif False:\n")),
    ("#157: standing: an old result that is not met is no older",
     edit("daw/scripts/daw_whole.py",
          "        elif later:\n",
          "        elif later and row[\"result\"] == MET:\n")),
    ("#157: standing: the merge of another part makes no result old",
     edit("daw/scripts/daw_whole.py",
          "for letter in sorted(merges)\n",
          "for letter in sorted({p[\"part\"] for p in rec[\"parts\"] if name in p[\"criteria\"]}\n"
          "                                                                  & set(merges))\n")),
    ("#157: standing: a part a result did not know of is no news",
     edit("daw/scripts/daw_whole.py",
          "row[\"merges\"].get(letter, ())]",
          "row[\"merges\"].get(letter, merges[letter])]")),
    ("#157: merges: what a dropped part merged is asked",
     edit("daw/scripts/daw_whole.py",
          "    for part in _alive(rec):\n"
          "        why = []\n",
          "    for part in rec[\"parts\"]:\n"
          "        why = []\n")),
    ("#157: close: one with a part open closes",
     edit("daw/scripts/daw_whole.py",
          "    _over(rec)\n"
          "    if not _alive(rec):\n",
          "    if not _alive(rec):\n")),
    ("#157: close: one whose parts were all dropped closes",
     edit("daw/scripts/daw_whole.py",
          "    if not _alive(rec):\n"
          "        raise Failed(\"every",
          "    if False:\n"
          "        raise Failed(\"every")),
    ("#157: close: a closed one is asked about again",
     edit("daw/scripts/daw_whole.py",
          "    if rec[\"closed\"]:\n"
          "        return {\"rec\": rec, \"now\": False}\n",
          "")),
    ("#157: close: the forge is not asked again what merged",
     edit("daw/scripts/daw_whole.py",
          "    numbers = numbers_of(_merges(root, rec))\n",
          "    numbers = {}\n")),
    ("#157: close: what is missing does not stop it",
     edit("daw/scripts/daw_whole.py",
          "        if left:\n"
          "            raise Failed(\"%s stays",
          "        if False:\n"
          "            raise Failed(\"%s stays")),
    ("#157: close: one thing that is missing is named, and not the rest",
     edit("daw/scripts/daw_whole.py",
          "                                                                   for what in left)))\n",
          "                                                                   for what in left[:1])))\n")),
    ("#157: close: a record whose parts changed is closed",
     edit("daw/scripts/daw_whole.py",
          "        _still(now, rec, \"the forge was asked\")\n",
          "")),
    ("#157: close: what it asks is the record it read first",
     edit("daw/scripts/daw_whole.py",
          "        left = standing(now, numbers)\n",
          "        left = standing(rec, numbers)\n")),
    ("#157: close: stopped stays in what is closed",
     edit("daw/scripts/daw_whole.py",
          "        new.pop(\"stopped\", None)         # what",
          "        pass         # what")),
    ("#157: close: the flag runs the tests",
     edit("daw/scripts/daw.py",
          "close=args.close)",
          "close=False)")),
    ("#157: unchecked: a closed one still waits for its check",
     edit("daw/scripts/daw_whole.py",
          "    if rec.get(\"closed\") or daw_tickets.open_parts(rec) or not _alive(rec):\n",
          "    if daw_tickets.open_parts(rec) or not _alive(rec):\n")),
    ("#157: unchecked: one with a part open waits for its check",
     edit("daw/scripts/daw_whole.py",
          "    if rec.get(\"closed\") or daw_tickets.open_parts(rec) or not _alive(rec):\n",
          "    if rec.get(\"closed\") or not _alive(rec):\n")),
    ("#157: unchecked: one whose parts were all dropped waits for its check",
     edit("daw/scripts/daw_whole.py",
          "    if rec.get(\"closed\") or daw_tickets.open_parts(rec) or not _alive(rec):\n",
          "    if rec.get(\"closed\") or daw_tickets.open_parts(rec):\n")),
    ("#157: unchecked: what is missing nowhere is asked of a repository",
     edit("daw/scripts/daw_whole.py",
          " for what in left if what[\"repo\"]})",
          " for what in left})")),
    ("#157: walk: what nobody checked is ready to close",
     edit("daw/scripts/family_next.py",
          "\"all-done\" if closed else \"unchecked\"",
          "\"all-done\"")),
    ("#157: walk: it does not ask whether a split was checked",
     edit("daw/scripts/family_next.py",
          "closed=daw_whole.unchecked(rec) is None)",
          "closed=True)")),
    ("#157: walk: a forge silent on the merges is no later merge",
     edit("daw/scripts/family_next.py",
          "            return 2\n"
          "        said = ",
          "            merges, unmerged = {}, []\n"
          "        said = ")),
    ("#157: walk: a later merge is not said",
     edit("daw/scripts/family_next.py",
          "daw_whole.numbers_of(merges), unmerged)",
          "{}, unmerged)")),
    ("#157: walk: a part with no merge is not said",
     edit("daw/scripts/family_next.py",
          "daw_whole.numbers_of(merges), unmerged)",
          "daw_whole.numbers_of(merges))")),
    ("#157: parent: merged and not checked, it ends",
     edit("daw/scripts/validate-transition.py",
          "    if said:\n"
          "        return said + \" Until",
          "    if False:\n"
          "        return said + \" Until")),
    ("#157: run: merged and not checked, a part is next",
     edit("daw/scripts/daw_run.py",
          "    if said:\n"
          "        return \"%s The run",
          "    if False:\n"
          "        return \"%s The run")),
    # P3 (#281): what is not met opens one more part, twice at most, and then the parent is
    # parked. One fault for each rule of both, of their two lines of the record and of `daw
    # notes` (tests/test_split_whole.py).
    ("#157: reopen: what is not met opens no part",
     edit("daw/scripts/daw_whole.py",
          "        if failed:\n",
          "        if False:\n")),
    ("#157: reopen: the criteria that were met beside it move too",
     edit("daw/scripts/daw_whole.py",
          "    names = sorted(set(failed) - {FLOW} or",
          "    names = sorted({c for p in rec[\"parts\"] if set(p[\"criteria\"]) & set(failed)\n"
          "                    for c in p[\"criteria\"]} or")),
    ("#157: reopen: the new part waits on another",
     edit("daw/scripts/daw_whole.py",
          "\"depends\": [], \"status\": \"active\"}",
          "\"depends\": [last], \"status\": \"active\"}")),
    ("#157: reopen: the new part is in another repository",
     edit("daw/scripts/daw_whole.py",
          "    repo = next(p[\"repo\"] for p in rec[\"parts\"] if set(p[\"criteria\"]) & set(names))\n",
          "    repo = rec[\"parts\"][-1][\"repo\"]\n")),
    ("#157: reopen: the letter is the number of the parts",
     edit("daw/scripts/daw_whole.py",
          "    letter = chr(ord(last) + 1)\n",
          "    letter = chr(ord(\"a\") + len(rec[\"parts\"]))\n")),
    ("#157: reopen: a letter follows z",
     edit("daw/scripts/daw_whole.py",
          "    if last == \"z\":\n",
          "    if False:\n")),
    ("#157: reopen: the reason of the new part is not written",
     edit("daw/scripts/daw_whole.py",
          "reasons=(rec.get(\"reasons\") or []) + [\n"
          "        {\"about\": letter, \"reason\": why, \"by\": \"daw whole\"}])\n",
          "reasons=rec.get(\"reasons\") or [])\n")),
    ("#157: reopen: the parts opened before are not counted",
     edit("daw/scripts/daw_whole.py",
          "opened=was + [letter]",
          "opened=[letter]")),
    ("#157: reopen: a third part opens",
     edit("daw/scripts/daw_tickets.py",
          "OPENED_MAX = 2\n",
          "OPENED_MAX = 3\n")),
    ("#157: write: stopped stays once every criterion is met",
     edit("daw/scripts/daw_whole.py",
          "            new.pop(\"stopped\", None)\n",
          "            pass\n")),
    ("#157: write: stopped goes with another repository's criterion not met",
     edit("daw/scripts/daw_whole.py",
          "        elif all(row[\"result\"] == MET for row in new[\"whole\"]):\n",
          "        else:\n")),
    ("#157: standing: stopped holds the parent alone",
     edit("daw/scripts/daw_whole.py",
          "    if out and rec.get(\"stopped\"):\n",
          "    if rec.get(\"stopped\"):\n")),
    ("#157: standing: nobody says that it is stopped",
     edit("daw/scripts/daw_whole.py",
          "    if out and rec.get(\"stopped\"):\n",
          "    if False:\n")),
    ("#157: park: a stopped parent is not parked",
     edit("daw/scripts/daw_whole.py",
          "            \"parked\": None if letter or",
          "            \"parked\": None if True or")),
    ("#157: park: one that cannot be made reads as nothing written",
     edit("daw/scripts/daw_whole.py",
          "        return None, str(why).rstrip(\".\")\n",
          "        raise Failed(str(why))\n")),
    ("#157: park: one there is already is written over",
     edit("daw/scripts/daw_park.py",
          "            if parked:\n"
          "                return False,",
          "            if False:\n"
          "                return False,")),
    ("#157: park: whether it is parked is this clone's copy to say",
     edit("daw/scripts/daw_park.py",
          "            wt = _where(there, ticket)[0]      # as origin has it now\n",
          "            wt = there\n")),
    ("#157: park: this checkout moves to the parent's branch",
     edit("daw/scripts/daw_lease.py",
          "    there = ticket_worktree(root, branch)\n"
          "    if there is not None:\n",
          "    there = ticket_worktree(root, branch) or root\n"
          "    if there is not None:\n")),
    ("#157: park: a branch on origin alone is not found",
     edit("daw/scripts/daw_lease.py",
          "        if ask.commit(root, \"refs/heads/\" + branch) is None:\n"
          "            what",
          "        if False:\n"
          "            what")),
    ("#157: park: the temporary worktree stays",
     edit("daw/scripts/daw_lease.py",
          "        _drop_apart(root, tree, top)\n",
          "        pass\n")),
    ("#157: record: one by repository may have parts the check opened",
     edit("daw/scripts/daw_tickets.py",
          "                           (\"opened\", \"Opened by the check\"), (\"stopped\"",
          "                           (\"stopped\"")),
    ("#157: record: one by repository may be stopped",
     edit("daw/scripts/daw_tickets.py",
          "(\"opened\", \"Opened by the check\"), (\"stopped\", \"Stopped\"),\n"
          "                           (\"contracts\"",
          "(\"opened\", \"Opened by the check\"),\n"
          "                           (\"contracts\"")),
    ("#157: record: the parts the check opened are lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          "    if rec.get(\"opened\"):\n"
          "        header",
          "    if False:\n"
          "        header")),
    ("#157: record: stopped is lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          "(\"criteria\", \"split\", \"stopped\", \"closed\")",
          "(\"criteria\", \"split\", \"closed\")")),
    ("#157: record: stopped may drive the terminal",
     edit("daw/scripts/daw_tickets.py",
          "    if rec.get(\"stopped\") is not None and cell_problem(rec[\"stopped\"]):\n",
          "    if False:\n")),
    ("#157: record: the check may have opened what is no part",
     edit("daw/scripts/daw_tickets.py",
          "    for n, letter in enumerate(opened):\n"
          "        if letter not in letters:\n",
          "    for n, letter in enumerate(opened):\n"
          "        if False:\n")),
    ("#157: record: the check may have opened one part twice",
     edit("daw/scripts/daw_tickets.py",
          "        if letter in opened[:n]:\n",
          "        if False:\n")),
    ("#157: record: the check may have opened three",
     edit("daw/scripts/daw_tickets.py",
          "    if len(opened) > OPENED_MAX:\n",
          "    if False:\n")),
    ("#157: record: a done part may take no criterion with none opened",
     edit("daw/scripts/daw_tickets.py",
          "    emptied = (\"done\",) if rec.get(\"opened\") else ()\n",
          "    emptied = (\"done\",)\n")),
    ("#157: record: an open part may take no criterion once one was opened",
     edit("daw/scripts/daw_tickets.py",
          "    emptied = (\"done\",) if rec.get(\"opened\") else ()\n",
          "    emptied = STATUSES if rec.get(\"opened\") else ()\n")),
    ("#157: notes: why the part was opened is not said",
     edit("daw/scripts/daw_split.py",
          "    if why:\n"
          "        lines += [\"\", \"## Reasons\"",
          "    if False:\n"
          "        lines += [\"\", \"## Reasons\"")),
    ("#157: notes: a part is told the reasons of others",
     edit("daw/scripts/daw_split.py",
          " if r[\"about\"] == row[\"part\"]]\n",
          "]\n")),
    ("#157: said: the part that was opened is not named",
     edit("daw/scripts/daw_whole.py",
          "    if got[\"opened\"]:\n",
          "    if False:\n")),
    # P4 (#282): the test of the whole flow, in the plan, in the record, in a drop, in the check
    # and in the part it opens; and before it, five rules of the other three parts that had no
    # fault (tests/test_split_whole_flow.py, tests/test_split_whole.py).
    ("#157: refused: a ticket with no record is one not split",
     edit("daw/scripts/daw_whole.py",
          "    if rec is None:\n"
          "        raise Failed(\"%s has no record",
          "    if False:\n"
          "        raise Failed(\"%s has no record")),
    ("#157: refused: what is no ticket is asked of the registry",
     edit("daw/scripts/daw_whole.py",
          "    if not daw_tickets._ID.match(ticket or \"\"):\n",
          "    if False:\n")),
    ("#157: refused: a ticket with no part here is looked at",
     edit("daw/scripts/daw_whole.py",
          "    if not mine:\n",
          "    if False:\n")),
    ("#157: no verdict: an origin no forge has is a refusal",
     edit("daw/scripts/daw_whole.py",
          "        raise NoVerdict(\"which repository",
          "        raise Failed(\"which repository")),
    ("#157: reopen: the part opens on the record it read first",
     edit("daw/scripts/daw_whole.py",
          "            new, letter = reopen(new, failed, commit)\n",
          "            new, letter = reopen(dict(rec, whole=new[\"whole\"]), failed, commit)\n")),
    ("#157: flow: a split is written with no test of the whole flow",
     edit("daw/scripts/daw_split.py",
          "    if owes_flow and not flow:\n",
          "    if False:\n")),
    ("#157: flow: a DOC ticket owes the test of the whole flow",
     edit("daw/scripts/daw_split.py",
          "owes_flow=not ticket.startswith(\"DOC-\"))",
          "owes_flow=True)")),
    ("#157: flow: the one a DOC ticket names is not looked at",
     edit("daw/scripts/daw_split.py",
          "    if flow and flow[\"part\"] in letters:\n",
          "    if owes_flow and flow and flow[\"part\"] in letters:\n")),
    ("#157: flow: any part may carry it",
     edit("daw/scripts/daw_split.py",
          "        if before:\n"
          "            out.append(\"the part `%s` carries",
          "        if False:\n"
          "            out.append(\"the part `%s` carries")),
    ("#157: flow: what a part waits on through another does not count",
     edit("daw/scripts/daw_split.py",
          "        left += new\n",
          "")),
    ("#157: flow: any key goes in the one of a plan",
     edit("daw/scripts/daw_split.py",
          "        plan[\"flow\"] = _object(plan[\"flow\"], _FLOW, \"`flow` of the plan\")\n",
          "        pass\n")),
    ("#157: flow: the split does not write it",
     edit("daw/scripts/daw_split.py",
          "    if \"flow\" in plan:\n"
          "        made[\"flow\"] = plan[\"flow\"]\n",
          "")),
    ("#157: flow: the box does not show who carries it",
     edit("daw/scripts/daw_split.py",
          "    if rec.get(\"flow\"):\n"
          "        out += [\"\", \"The whole flow",
          "    if False:\n"
          "        out += [\"\", \"The whole flow")),
    ("#157: flow: DEFINE is not told to name one",
     edit("daw/rules/define.instructions.md",
          "**The test of the whole flow** walks",
          "**A test** walks")),
    ("#157: flow: one by repository may have it",
     edit("daw/scripts/daw_tickets.py",
          "                           (\"flow\", \"Flow\"),\n",
          "")),
    ("#157: flow: what is no part may carry it",
     edit("daw/scripts/daw_tickets.py",
          "    if part not in letters:\n"
          "        raise Invalid(\"%s: `Flow`",
          "    if part not in letters:\n"
          "        return\n"
          "        raise Invalid(\"%s: `Flow`")),
    ("#157: flow: a part that was dropped may carry it",
     edit("daw/scripts/daw_tickets.py",
          "    if is_dropped(letters[part]) or not letters[part][\"criteria\"]:\n",
          "    if not (is_dropped(letters[part]) or letters[part][\"criteria\"]):\n")),
    ("#157: flow: a part with no criterion may carry it",
     edit("daw/scripts/daw_tickets.py",
          "    if is_dropped(letters[part]) or not letters[part][\"criteria\"]:\n",
          "    if is_dropped(letters[part]):\n")),
    ("#157: flow: its test may drive the terminal",
     edit("daw/scripts/daw_tickets.py",
          "    why = cell_problem(test)\n",
          "    why = None\n")),
    ("#157: flow: its test may name none",
     edit("daw/scripts/daw_tickets.py",
          "    if not all(test.partition(\"::\")[::2]):\n",
          "    if False:\n")),
    ("#157: flow: it is lost on the next write",
     edit("daw/scripts/daw_tickets.py",
          "    if rec.get(\"flow\"):\n"
          "        header",
          "    if False:\n"
          "        header")),
    ("#157: flow: a result of it needs no line",
     edit("daw/scripts/daw_tickets.py",
          "            if not flow:\n",
          "            if False:\n")),
    ("#157: flow: it may have two results",
     edit("daw/scripts/daw_tickets.py",
          "        if what in seen:\n",
          "        if m and what in seen:\n")),
    ("#157: flow: it stays with the part that was dropped",
     edit("daw/scripts/daw_split.py",
          "    if flow[\"part\"] == letter:\n",
          "    if False:\n")),
    ("#157: flow: of several the first letter takes it over",
     edit("daw/scripts/daw_split.py",
          "    return max((name for name in among",
          "    return min((name for name in among")),
    ("#157: flow: a part another waits on takes it over",
     edit("daw/scripts/daw_split.py",
          "if name not in waited), default=None)",
          "), default=None)")),
    ("#157: flow: a done part takes it over before an open one",
     edit("daw/scripts/daw_split.py",
          "last_of(parts, able) or max(near or done, default=None)",
          "max(near or done, default=None) or last_of(parts, able)")),
    ("#157: flow: a done part of any repository takes it over",
     edit("daw/scripts/daw_split.py",
          "max(near or done, default=None)",
          "max(done, default=None)")),
    ("#157: flow: a repository written another way is another",
     edit("daw/scripts/daw_split.py",
          "if rows[n][\"repo\"].lower() == rows[letter][\"repo\"].lower()]",
          "if rows[n][\"repo\"] == rows[letter][\"repo\"]]")),
    ("#157: flow: a done part left with no criterion takes it over",
     edit("daw/scripts/daw_split.py",
          "for p in parts if p[\"criteria\"] and p[\"part\"] not in able]",
          "for p in parts if p[\"part\"] not in able + [letter]]")),
    ("#157: flow: what came of it stays when it goes",
     edit("daw/scripts/daw_split.py",
          "                               if r[\"criterion\"] != daw_tickets.FLOW])\n",
          "                               ])\n")),
    ("#157: flow: who carries it after a drop merges before another",
     edit("daw/scripts/daw_split.py",
          " or n in able and n not in before]",
          "]")),
    ("#157: flow: what a part that is over waited on is waited on still",
     edit("daw/scripts/daw_split.py",
          "        row, before = rows[flow[\"part\"]], waited_on(still,",
          "        row, before = rows[flow[\"part\"]], waited_on(parts,")),
    ("#157: flow: who carries it waits twice on what it waited on",
     edit("daw/scripts/daw_split.py",
          " or n in able and n not in before]",
          " or n in able and n != flow[\"part\"]]")),
    ("#157: flow: a drop does not say who carries it",
     edit("daw/scripts/daw_split.py",
          "    elif had and had[\"part\"] != flow[\"part\"]:\n",
          "    elif False:\n")),
    ("#157: flow: a drop does not say that it goes",
     edit("daw/scripts/daw_split.py",
          "    if had and not flow:\n",
          "    if had and not flow:\n"
          "        flow = had\n"
          "    if False:\n")),
    ("#157: flow: it keeps no parent open",
     edit("daw/scripts/daw_whole.py",
          "    return out + ([(FLOW, _carrier(rec)[\"repo\"])] if rec.get(\"flow\") else [])\n",
          "    return out\n")),
    ("#157: flow: the repository of another part answers for it",
     edit("daw/scripts/daw_whole.py",
          "[(FLOW, _carrier(rec)[\"repo\"])]",
          "[(FLOW, rec[\"parts\"][0][\"repo\"])]")),
    ("#157: flow: its test is not run",
     edit("daw/scripts/daw_whole.py",
          "    if flow and flow[\"part\"] in [part[\"part\"] for part in parts]:\n",
          "    if False:\n")),
    ("#157: flow: it is run where no part carries it",
     edit("daw/scripts/daw_whole.py",
          "    if flow and flow[\"part\"] in [part[\"part\"] for part in parts]:\n",
          "    if flow:\n")),
    ("#157: flow: its result goes before the criteria",
     edit("daw/scripts/daw_whole.py",
          "    return float(\"inf\") if criterion == FLOW",
          "    return -1 if criterion == FLOW")),
    ("#157: flow: the level its own part marks is not the first",
     edit("daw/scripts/daw_whole.py",
          "(p[\"part\"] == flow[\"part\"], p[\"part\"])",
          "p[\"part\"]")),
    ("#157: flow: the level another part marked is not asked",
     edit("daw/scripts/daw_whole.py",
          "            parts, key=lambda p: (p[\"part\"]",
          "            [p for p in parts if p[\"part\"] == flow[\"part\"]], key=lambda p: (p[\"part\"]")),
    ("#157: flow: the first part that marked it says its level",
     edit("daw/scripts/daw_whole.py",
          "(p[\"part\"] == flow[\"part\"], p[\"part\"])",
          "(p[\"part\"] == flow[\"part\"],)")),
    ("#157: flow: one that changed while the tests ran is written over",
     edit("daw/scripts/daw_whole.py",
          "    return rec.get(\"flow\"), [(p[\"part\"]",
          "    return None, [(p[\"part\"]")),
    ("#157: flow: what another repository answered is lost",
     edit("daw/scripts/daw_whole.py",
          "    asked = {_number(name) for name, _ in _asked_of(rec)}\n",
          "    asked = {_number(name) for name, _ in _asked_of(rec) if name != FLOW}\n")),
    ("#157: flow: it is counted as a criterion",
     edit("daw/scripts/daw_whole.py",
          " for row in rows if row[\"criterion\"] != FLOW]\n",
          " for row in rows]\n")),
    ("#157: flow: alone, it opens what every part took",
     edit("daw/scripts/daw_whole.py",
          " or carrier[\"criteria\"], key=_number)",
          " or [c for p in rec[\"parts\"] for c in p[\"criteria\"]],\n"
          "                   key=_number)")),
    ("#157: flow: beside a criterion, what its part took opens too",
     edit("daw/scripts/daw_whole.py",
          "    names = sorted(set(failed) - {FLOW} or carrier[\"criteria\"], key=_number)\n",
          "    names = sorted(set(failed) - {FLOW} | set(carrier[\"criteria\"] if FLOW in failed else ()),\n"
          "                   key=_number)\n")),
    ("#157: flow: the reason of the new part does not name it",
     edit("daw/scripts/daw_whole.py",
          "                               for name in sorted(failed, key=_number)))\n",
          "                               for name in names if name in failed))\n")),
    ("#157: flow: the part that opens does not carry it",
     edit("daw/scripts/daw_whole.py",
          "    if flow and carrier[\"repo\"].lower() == repo.lower():\n",
          "    if False:\n")),
    ("#157: flow: it moves to a repository without its test",
     edit("daw/scripts/daw_whole.py",
          "    if flow and carrier[\"repo\"].lower() == repo.lower():\n",
          "    if flow:\n")),
    ("#157: flow: nobody says that the part that opened carries it",
     edit("daw/scripts/daw_whole.py",
          "whole flow\" if flow else \"\", part[\"ticket\"],",
          "whole flow\" if False else \"\", part[\"ticket\"],")),
    ("#157: flow: the notes of its part do not say its test",
     edit("daw/scripts/daw_split.py",
          "    if flow and flow[\"part\"] == row[\"part\"]:\n",
          "    if False:\n")),
    ("#157: flow: the notes of every part say its test",
     edit("daw/scripts/daw_split.py",
          "    if flow and flow[\"part\"] == row[\"part\"]:\n",
          "    if flow:\n")),
    # #259: each ticket keeps the version of the graph it was opened under. One fault for
    # each caller that stops asking for it, each way the state's `graph` is lost or let
    # change, each rule that takes a type for another tier, each name of a type and each
    # thing version 2 of the graph holds, killed by tests/test_graph_version.py.
    ("#259 graph_for: a missing version is replaced by version 1",
     edit("daw/scripts/validate-transition.py",
          "    if not os.path.isfile(path):\n        raise Block(\n            f\"this ticket walks",
          "    if not os.path.isfile(path):\n        return _load_graph(graph_path)\n    if False:\n        raise Block(\n            f\"this ticket walks")),
    ("#259 graph_for: a value that names no version is read as one",
     edit("daw/scripts/validate-transition.py",
          "    if not (isinstance(version, str) and _GRAPH_VERSION.fullmatch(version)):\n",
          "    if False:\n")),
    ("#259 version: the hook judges a write by version 1",
     edit("daw/scripts/validate-transition.py",
          "        graph = graph_of_edge(graph_path, old_state, new_state)\n",
          "        graph = _load_graph(graph_path)\n")),
    ("#259 version: the hook judges what is on the disk by version 1",
     edit("daw/scripts/validate-transition.py",
          "    graph = graph_for(graph_path, {\"graph\": run_graph(disk_state)})\n",
          "    graph = _load_graph(graph_path)\n")),
    ("#259 version: the helper judges a claim and a block by version 1",
     edit("daw/scripts/transition.py",
          "    graph = _graph_or_exit(vt, vt.graph_for, args.graph, old_state)\n",
          "    graph = vt._load_graph(args.graph)\n")),
    ("#259 version: the helper judges an edge by version 1",
     edit("daw/scripts/transition.py",
          "    graph = _graph_or_exit(vt, vt.graph_of_edge, args.graph, old_state, new_state)\n",
          "    graph = vt._load_graph(args.graph)\n")),
    ("#259 version: `daw verify` replays a run on version 1",
     edit("daw/scripts/daw_verify.py",
          "vt.graph_for(GRAPH, {\"graph\": vt.run_graph(state)})",
          "vt._load_graph(GRAPH)")),
    ("#259 version: `daw report` reads the way back in version 1",
     edit("daw/scripts/daw.py",
          "vt.graph_for(_GRAPH, {\"graph\": version})",
          "vt.graph_for(_GRAPH, {})")),
    ("#259 version: the closing edge forgets the one the ticket walked",
     edit("daw/scripts/validate-transition.py",
          "{\"graph\": old_state.get(\"graph\") if version is None else version}",
          "{\"graph\": version}")),
    ("#259 version: a closed run names none",
     edit("daw/scripts/validate-transition.py",
          "    return next((e.get(\"graph\") for e in reversed(run) if e.get(\"graph\") is not None), None)\n",
          "    return None\n")),
    ("#259 version: a closed run takes the one of the run before it",
     edit("daw/scripts/validate-transition.py",
          "    run = [e for e in history[_last_idle_reset_index(history):] if",
          "    run = [e for e in history if")),
    ("#259 state: a type leaves CLASSIFY with no `graph`",
     edit("daw/scripts/transition.py",
          "            _keep(new_state, \"graph\", vt.graph_of_type(new_state.get(\"tier\")))\n",
          "")),
    ("#259 state: the entry of an edge is not stamped with it",
     edit("daw/scripts/transition.py",
          "        entry[\"graph\"] = run_graph\n",
          "        pass\n")),
    ("#259 state: the entry of a claim is not stamped with it",
     edit("daw/scripts/transition.py",
          "            event[\"graph\"] = old_state[\"graph\"]\n",
          "            pass\n")),
    ("#259 state: it is not reset at IDLE",
     edit("daw/scripts/transition.py",
          "        for key in (\"graph\", \"steps\"):\n",
          "        for key in (\"steps\",):\n")),
    ("#259 state: a resume and a split child do not take it back",
     edit("daw/scripts/transition.py",
          "        _keep(new_state, \"graph\", vt.reentry_graph(history, len(history), entry))\n",
          "")),
    ("#259 state: the file of an old ticket gains the key",
     edit("daw/scripts/transition.py",
          "    if value is not None or field in state:\n",
          "    if True:\n")),
    ("#259 guard: nothing guards `graph`",
     edit("daw/scripts/validate-transition.py",
          "    _check_graph(old_state, new_state, appended, old_h)\n",
          "")),
    ("#259 guard: any value is a version",
     edit("daw/scripts/validate-transition.py",
          "    if raw_new is not None and raw_new not in GRAPH_VALUES:\n",
          "    if False:\n")),
    ("#259 guard: it changes outside CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "    if old_graph != raw_new and not back_in and",
          "    if False and")),
    ("#259 guard: a ticket comes back from a pause under another version",
     edit("daw/scripts/validate-transition.py",
          "            if raw_new != expected:\n                raise Block(\n                    f\"`graph`",
          "            if False:\n                raise Block(\n                    f\"`graph`")),
    ("#259 guard: a type has no version and an old tier has one",
     edit("daw/scripts/validate-transition.py",
          "    if raw_new != graph_of_type(tier):\n",
          "    if False:\n")),
    ("#259 guard: IDLE keeps it",
     edit("daw/scripts/validate-transition.py",
          "    if new_state.get(\"graph\") is not None:\n        raise Block(\n            f\"at IDLE",
          "    if False:\n        raise Block(\n            f\"at IDLE")),
    ("#259 rules: a FEAT is judged as a FIX",
     edit("daw/scripts/daw_receipt.py",
          "\"FEAT\": \"FEATURE\"",
          "\"FEAT\": \"FIX\"")),
    ("#259 rules: a BUG is judged as a FEATURE",
     edit("daw/scripts/daw_receipt.py",
          "\"BUG\": \"FIX\"",
          "\"BUG\": \"FEATURE\"")),
    ("#259 rules: a DOC is judged as a QUICK-FIX",
     edit("daw/scripts/daw_receipt.py",
          "\"DOC\": \"FEATURE\"",
          "\"DOC\": \"QUICK-FIX\"")),
    ("#259 rules: a TASK is judged as a QUICK-FIX",
     edit("daw/scripts/daw_receipt.py",
          "\"TASK\": \"FEATURE\"",
          "\"TASK\": \"QUICK-FIX\"")),
    ("#259 rules: an old tier is not judged by its own",
     edit("daw/scripts/daw_receipt.py",
          "    return RULES_TIER.get(tier, tier)\n",
          "    return RULES_TIER.get(tier)\n")),
    ("#259 rules: validate_prd.py reads the type and no rule of its tier",
     edit("daw/scripts/validate_prd.py",
          "    rules = daw_receipt.rules_tier(args.tier) ",
          "    rules = args.tier ")),
    ("#259 rules: the change of a type is asked for less",
     edit("daw/scripts/validate_prd.py",
          "_judge_change(parsed, daw_receipt.rules_tier(args.tier),",
          "_judge_change(parsed, args.tier,")),
    ("#259 rules: validate_spec.py reads a BUG's fix-plan as a spec",
     edit("daw/scripts/validate_spec.py",
          "    rules = daw_receipt.rules_tier(args.tier) ",
          "    rules = args.tier ")),
    ("#259 rules: validate_verify.py reads a BUG's report as a FEATURE's",
     edit("daw/scripts/validate_verify.py",
          "    rules = daw_receipt.rules_tier(args.tier) ",
          "    rules = args.tier ")),
    ("#259 rules: the receipt of a change names the tier and not the type",
     edit("daw/scripts/validate_prd.py",
          "proposal_path, \"prd\", sealed, args.tier,",
          "proposal_path, \"prd\", sealed, daw_receipt.rules_tier(args.tier),")),
    ("#259 rules: the receipt of a verdict names the tier and not the type",
     edit("daw/scripts/validate_verify.py",
          "args.report, \"verify\", text, args.tier)",
          "args.report, \"verify\", text, rules)")),
    ("#259 rules: a type leaves CLASSIFY without `specs`",
     edit("daw/scripts/validate-transition.py",
          "    return rules_tier(tier) in SPECS_TIERS\n",
          "    return tier in SPECS_TIERS\n")),
    ("#259 rules: the define gate asks a BUG for a change",
     edit("daw/scripts/validate-transition.py",
          "rules_tier(state.get(\"tier\") or \"\")\n",
          "state.get(\"tier\") or \"\"\n")),
    ("#259 rules: the define gate names the command of another tier",
     edit("daw/scripts/validate-transition.py",
          "                   state.get(\"tier\") or \"FEATURE\"))\n",
          "                   \"FEATURE\"))\n")),
    ("#259 rules: a BUG may not leave what is described as it is",
     edit("daw/scripts/daw_specs.py",
          "    return daw_receipt.rules_tier(tier) in FIXES\n",
          "    return tier in FIXES\n")),
    ("#259 rules: a BUG is asked for a fix-brief",
     edit("daw/scripts/daw_specs.py",
          "if daw_receipt.rules_tier(tier) == \"FIX\"\n",
          "if tier == \"FIX\"\n")),
    ("#259 rules: a BUG that alters what is described is refused as a QUICK-FIX",
     edit("daw/scripts/daw_specs.py",
          "    doc, tier = approved_document(ticket, tier), daw_receipt.rules_tier(tier)\n",
          "    doc = approved_document(ticket, tier)\n")),
    ("#259 rules: the blocks of a type's spec run in no run of their own",
     edit("daw/scripts/daw_blocks.py",
          "    if daw_receipt.rules_tier(st.get(\"tier\")) != \"FEATURE\":\n",
          "    if st.get(\"tier\") != \"FEATURE\":\n")),
    ("#259 rules: the status box shows a BUG's change as its what",
     edit("daw/scripts/transition.py",
          "daw_receipt.rules_tier(state.get(\"tier\")) in (\"FIX\", \"QUICK-FIX\")",
          "state.get(\"tier\") in (\"FIX\", \"QUICK-FIX\")")),
    ("#259 names: a BUG's ID is another prefix",
     edit("daw/scripts/daw_tickets.py",
          "\"BUG\": \"FIX\"",
          "\"BUG\": \"FEAT\"")),
    ("#259 names: a FEAT's ID is another prefix",
     edit("daw/scripts/daw_tickets.py",
          "\"FEAT\": \"FEAT\"",
          "\"FEAT\": \"TASK\"")),
    ("#259 names: a DOC's ID is another prefix",
     edit("daw/scripts/daw_tickets.py",
          "\"DOC\": \"DOC\"",
          "\"DOC\": \"TASK\"")),
    ("#259 names: a TASK's ID is another prefix",
     edit("daw/scripts/daw_tickets.py",
          "\"TASK\": \"TASK\"",
          "\"TASK\": \"DOC\"")),
    ("#259 names: `DOC-` and `TASK-` are no ticket IDs",
     edit("daw/scripts/daw_tickets.py",
          "(FEAT|FIX|DISC|DOC|TASK)",
          "(FEAT|FIX|DISC)")),
    ("#259 names: a BUG's branch is another prefix",
     edit("daw/scripts/daw_state.py",
          "\"BUG\": \"fix\"",
          "\"BUG\": \"feat\"")),
    ("#259 names: a DOC's branch is another prefix",
     edit("daw/scripts/daw_state.py",
          "\"DOC\": \"docs\"",
          "\"DOC\": \"chore\"")),
    ("#259 names: a TASK's branch is another prefix",
     edit("daw/scripts/daw_state.py",
          "\"TASK\": \"chore\"",
          "\"TASK\": \"docs\"")),
    ("#259 names: a FEAT's branch is another prefix",
     edit("daw/scripts/daw_state.py",
          "\"FEAT\": \"feat\"",
          "\"FEAT\": \"chore\"")),
    ("#259 names: `transition.py` takes no `--type`",
     edit("daw/scripts/transition.py",
          "    ap.add_argument(\"--type\", \"--tier\",",
          "    ap.add_argument(\"--tier\",")),
    ("#259 names: `daw new` takes no `--type`",
     edit("daw/scripts/daw.py",
          "    new.add_argument(\"--type\", \"--tier\",",
          "    new.add_argument(\"--tier\",")),
    ("#259 names: `/daw-explore` proposes no type",
     edit("daw/scripts/daw_explore.py",
          "TIERS = (\"FEAT\", \"BUG\", \"DOC\", \"TASK\")",
          "TIERS = ()")),
    ("#259 names: the types of version 2 are not read",
     edit("daw/scripts/daw_receipt.py",
          "                         (\"transition-graph-2.json\", tuple(RULES_TIER))):\n",
          "                         ):\n")),
    ("#259 names: with no graph to read no tier is known",
     edit("daw/scripts/daw_receipt.py",
          "        found.update(names or known)\n",
          "        found.update(names)\n")),
    ("#259 schema: the state does not know a type",
     edit("daw/state.schema.json",
          "\"FEAT\", \"BUG\", \"DOC\",\n                      \"TASK\", null]",
          "\"FEAT\", \"BUG\",\n                      \"TASK\", null]")),
    ("#259 schema: the state takes any version",
     edit("daw/state.schema.json",
          "\"type\": [\"string\", \"null\"], \"enum\": [\"2\", null]}",
          "\"type\": [\"string\", \"null\"]}")),
    ("#259 schema: the record does not know a type",
     edit("daw/ticket-record.schema.json",
          "\"DISCOVERY\", \"FEAT\", \"BUG\", \"DOC\", \"TASK\"]",
          "\"DISCOVERY\", \"FEAT\", \"BUG\", \"DOC\"]")),
    ("#259 lint: the types of version 2 are not read",
     edit("scripts/lint_method.py",
          "        tiers.update(graph.get(\"tiers\", {}))\n",
          "        tiers = tiers or graph.get(\"tiers\", {})\n")),
    ("#259 lint: a word that holds a type documents it",
     edit("scripts/lint_method.py",
          "                         if not re.search(r\"(?<![\\w-])%s(?![\\w-])\" % re.escape(t), text))\n",
          "                         if t not in text)\n")),
    ("#259 versions: the format of version 2 is not checked",
     edit("scripts/check_versions.py",
          "    graphs = [\"daw/rules/transition-graph.json\"] + sorted(\n",
          "    graphs = [\"daw/rules/transition-graph.json\"] + 0 * sorted(\n")),
    ("#259 graph 2: a type owes no threat model",
     json_edit("daw/rules/transition-graph-2.json",
               lambda d: d["tiers"]["FEAT"]["PLAN->CODE"]["gates"].remove("threat"))),
    ("#259 graph 2: going back from CODE keeps the gates of PLAN",
     json_edit("daw/rules/transition-graph-2.json",
               lambda d: d["tiers"]["FEAT"]["CODE->PLAN"].pop("clears"))),
    ("#259 graph 2: a type has an edge of its own that skips VERIFY",
     json_edit("daw/rules/transition-graph-2.json",
               lambda d: d["tiers"]["DOC"].update({"CODE->CLOSEOUT": {"gates": []}}))),
    ("#259 graph 1: the path of the tickets already open is edited",
     json_edit("daw/rules/transition-graph.json",
               lambda d: d["tiers"]["FIX"].update({"CODE->CLOSEOUT": {"gates": []}}))),
    # #260: what a ticket owes, by the files it names, and the gates its edges pass.
    ("#260 files: the ones of the box are not read",
     edit("daw/scripts/daw_steps.py",
          "    files = list(box)\n",
          "    files = []\n")),
    ("#260 files: the cause of a BUG is not read",
     edit("daw/scripts/daw_steps.py",
          "    if type_ == \"BUG\":\n        files += named_by",
          "    if False:\n        files += named_by")),
    ("#260 files: a cause is read for every type",
     edit("daw/scripts/daw_steps.py",
          "    if type_ == \"BUG\":\n        files += named_by",
          "    if True:\n        files += named_by")),
    ("#260 files: the Spec is not read",
     edit("daw/scripts/daw_steps.py",
          "            files += named\n",
          "            pass\n")),
    ("#260 doubt: a ticket with no `steps` owes what its type owes",
     edit("daw/scripts/daw_steps.py",
          "            raise _Untold(\"the ticket's state has no `steps`\")\n",
          "            steps = {\"files\": [], \"added\": []}\n")),
    ("#260 doubt: `steps` of another shape is used",
     edit("daw/scripts/daw_steps.py",
          "        if wrong:\n            raise _Untold(wrong)\n",
          "")),
    ("#260 doubt: no file named by now owes what the type owes",
     edit("daw/scripts/daw_steps.py",
          "        if not files and not (type_ == \"FEAT\"",
          "        if False and not (type_ == \"FEAT\"")),
    ("#260 doubt: a FEAT in DEFINE owes every step",
     edit("daw/scripts/daw_steps.py",
          " and not (type_ == \"FEAT\" and now.get(\"phase\") == \"DEFINE\"):\n",
          ":\n")),
    ("#260 doubt: a Spec that names no file is passed over",
     edit("daw/scripts/daw_steps.py",
          "            if not named:\n",
          "            if False:\n")),
    ("#260 doubt: a document nobody can read is not there",
     edit("daw/scripts/daw_steps.py",
          "            raise _Untold(\"%s cannot be read: it is not a regular file\" % rel)\n",
          "            return None\n")),
    ("#260 doubt: a step added by name is lost when every step is owed",
     edit("daw/scripts/daw_steps.py",
          "if step in _every(type_) or step in added]",
          "if step in _every(type_)]")),
    ("#260 config: the rules are the live ones",
     edit("daw/scripts/daw_steps.py",
          "        data = _recorded(root, ticket, state)\n",
          "        data = daw_config._effective(daw_config.levels_for(root))[0]\n")),
    ("#260 config: of a closed ticket it is whatever its folder holds",
     edit("daw/scripts/daw_steps.py",
          "            expected = {\"digest\": seen[-1],",
          "            expected = {\"digest\": json.load(open(daw_config.record_path(root, ticket)))[\"digest\"],")),
    ("#260 carried: a closed or paused ticket is read from its reset header",
     edit("daw/scripts/daw_steps.py",
          "    if state.get(\"phase\", \"IDLE\") != \"IDLE\":\n        return state\n",
          "    if True:\n        return state\n")),
    ("#260 cause: a line that is no path is skipped",
     edit("daw/scripts/daw_steps.py",
          "            if not item:\n",
          "            if item is None:\n                continue\n            if not item:\n")),
    ("#260 cause: one that names no file is no doubt",
     edit("daw/scripts/daw_steps.py",
          "    if not files:\n        raise _Untold(\"no file is named under",
          "    if False:\n        raise _Untold(\"no file is named under")),
    ("#260 gates: `define` is not for the cause",
     edit("daw/scripts/daw_steps.py",
          "\"define\": (\"cause\", \"change\")",
          "\"define\": (\"change\",)")),
    ("#260 gates: `tests` is not for the test of a bug",
     edit("daw/scripts/daw_steps.py",
          "\"tests\": (\"test-first\", \"bug-test\")",
          "\"tests\": (\"test-first\",)")),
    ("#260 gates: one nobody knows is passed",
     edit("daw/scripts/daw_steps.py",
          "for gate in gates if gate in OF_GATE and not steps & set(OF_GATE[gate])]",
          "for gate in gates if not steps & set(OF_GATE.get(gate, ()))]")),
    ("#260 command: a ticket of version 1 is answered for",
     edit("daw/scripts/daw_steps.py",
          "    if carried(state).get(\"tier\") not in TYPES:\n",
          "    if False:\n")),
    ("#260 command: what is still to be named is not said",
     edit("daw/scripts/daw_steps.py",
          "    return rows, bool(files)\n",
          "    return rows, True\n")),
    ("#260 command: an ID takes a question of its own",
     edit("daw/scripts/daw.py",
          "        if args.ticket is not None and (args.type is not None or args.file or args.owe):\n",
          "        if False:\n")),
    ("#260 steps: nothing guards it",
     edit("daw/scripts/validate-transition.py",
          "    _check_steps(old_state, new_state, appended, old_h)\n",
          "")),
    ("#260 steps: any shape is one",
     edit("daw/scripts/validate-transition.py",
          "        if wrong:\n            raise Block(f\"{wrong}, got",
          "        if False:\n            raise Block(f\"{wrong}, got")),
    ("#260 steps: it changes outside CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "        if old_steps != raw_new and not back_in",
          "        if False and not back_in")),
    ("#260 steps: a ticket comes back from a pause with others",
     edit("daw/scripts/validate-transition.py",
          "                expected = reentry_steps(history, len(history_before) + idx, e)\n",
          "                expected = raw_new\n")),
    ("#260 steps: a ticket of version 1 has it",
     edit("daw/scripts/validate-transition.py",
          "        if raw_new is not None and new_state.get(\"graph\") is None:\n",
          "        if False:\n")),
    ("#260 steps: an entry of the run carries others",
     edit("daw/scripts/validate-transition.py",
          "        if stamp != carried:\n",
          "        if False:\n")),
    ("#260 steps: IDLE keeps it",
     edit("daw/scripts/validate-transition.py",
          "    if new_state.get(\"steps\") is not None:\n",
          "    if False:\n")),
    ("#260 steps: a type leaves CLASSIFY with none",
     edit("daw/scripts/transition.py",
          "            if new_state.get(\"graph\") is not None:\n",
          "            if False:\n")),
    ("#260 steps: the entry of an edge is not stamped with it",
     edit("daw/scripts/transition.py",
          "        entry[\"steps\"] = run_steps\n",
          "        pass\n")),
    ("#260 steps: the entry of a claim is not stamped with it",
     edit("daw/scripts/transition.py",
          "            event[\"steps\"] = old_state[\"steps\"]\n",
          "            pass\n")),
    ("#260 steps: it is not reset at IDLE",
     edit("daw/scripts/transition.py",
          "        for key in (\"graph\", \"steps\"):\n",
          "        for key in (\"graph\",):\n")),
    ("#260 steps: a resume and a split child do not take it back",
     edit("daw/scripts/transition.py",
          "        _keep(new_state, \"steps\", vt.reentry_steps(history, len(history), entry))\n",
          "")),
    ("#260 box: `--file` goes on any edge",
     edit("daw/scripts/transition.py",
          "        if (_phase != \"CLASSIFY\" or args.to in (None, \"IDLE\", \"CLASSIFY\")\n",
          "        if (False\n")),
    ("#260 box: `--owe` takes a step nobody knows",
     edit("daw/scripts/transition.py",
          "            daw_steps.known(_type, args.owe)\n",
          "            pass\n")),
    ("#260 box: a TASK with no file is not told what it will owe",
     edit("daw/scripts/transition.py",
          "new_state.get(\"tier\") in (\"DOC\", \"TASK\")",
          "new_state.get(\"tier\") in (\"DOC\",)")),
    ("#260 passed: `validate()` does not look at it",
     edit("daw/scripts/validate-transition.py",
          "        _check_passed(graph, tier, entry)\n",
          "        pass\n")),
    ("#260 passed: any entry may carry it",
     edit("daw/scripts/validate-transition.py",
          "    if not gates:\n        raise Block(\n            f\"the history entry {arrow} carries",
          "    if False:\n        raise Block(\n            f\"the history entry {arrow} carries")),
    ("#260 passed: any shape is one",
     edit("daw/scripts/validate-transition.py",
          "    if not (isinstance(rows, list) and rows and all(\n",
          "    if False and not (isinstance(rows, list) and rows and all(\n")),
    ("#260 passed: an edge passes the gates of another",
     edit("daw/scripts/validate-transition.py",
          "    if len(set(names)) != len(names) or not set(names) <= set(gates):\n",
          "    if False:\n")),
    ("#260 passed: a pause at CLOSEOUT is the edge that closes",
     edit("daw/scripts/validate-transition.py",
          " or src == IDLE\n            or (dst == IDLE and _is_walkaway(entry))):\n",
          " or src == IDLE):\n")),
    ("#260 passed: the edge still asks for what it passed",
     edit("daw/scripts/validate-transition.py",
          "                if gate in _passing(entry):\n",
          "                if False:\n")),
    ("#260 passed: the write hook takes what is written",
     edit("daw/scripts/validate-transition.py",
          "            reason = passed_refusal(root, new_state, graph, _nh[len(_oh):])\n",
          "            reason = None\n")),
    ("#260 passed: the post hook takes what is written",
     edit("daw/scripts/validate-transition.py",
          "              or passed_refusal(daw_state.root_of(state_path), disk_state, graph, landed)\n",
          "              or None\n")),
    ("#260 passed: the post hook does not compare it with the journal",
     edit("daw/scripts/validate-transition.py",
          "    reason = (journal_differs(state_path, disk_state)\n",
          "    reason = (None\n")),
    ("#260 passed: the write hook asks for the evidence of a gate that was passed",
     edit("daw/scripts/validate-transition.py",
          "owed.extend(g for g in _cfg.get(\"gates\") or [] if g not in _passing(_nh[-1]))",
          "owed.extend(_cfg.get(\"gates\") or [])")),
    ("#260 passed: the post hook asks for the evidence of a gate that was passed",
     edit("daw/scripts/validate-transition.py",
          "owed.extend(g for g in cfg.get(\"gates\") or [] if g not in _passing(entry))",
          "owed.extend(cfg.get(\"gates\") or [])")),
    ("#260 passed: it is computed again and not compared",
     edit("daw/scripts/validate-transition.py",
          "        if (held or []) != want:\n",
          "        if False:\n")),
    ("#260 passed: a reason of its own is DAW's",
     edit("daw/scripts/validate-transition.py",
          "            return \"its reason for `%s` is not the one DAW writes\" % gate\n",
          "            return None\n")),
    ("#260 passed: an earlier edge is never asked about again",
     edit("daw/scripts/validate-transition.py",
          "    why = standing_refusal(root, state, graph, taken, rows)\n",
          "    why = None\n")),
    ("#260 passed: the helper does not write it",
     edit("daw/scripts/transition.py",
          "            _entry[\"passed\"] = _passed\n",
          "            pass\n")),
    ("#260 passed: the helper does not ask about the earlier edges",
     edit("daw/scripts/transition.py",
          "        reason = vt.passed_refusal(_root, new_state, graph, _appended)\n",
          "        reason = None\n")),
    ("#260 passed: history.md does not say it",
     edit("daw/scripts/validate-transition.py",
          "    return \" · passed: \" + \"; \".join(said) if said else \"\"\n",
          "    return \"\"\n")),
    ("#260 passed: the status box lists the gates nobody owes",
     edit("daw/scripts/transition.py",
          "                    if owed is None or g in owed]",
          "                    if True]")),
    ("#260 standing: an edge the ticket went back over stands",
     edit("daw/scripts/validate-transition.py",
          "            stands.pop(\"%s->%s\" % (dst, src), None)\n",
          "            pass\n")),
    ("#260 standing: the edges of a split parent are its child's",
     edit("daw/scripts/validate-transition.py",
          "entry.get(\"ticket\") not in (None, ticket):\n        ",
          "False:\n        ")),
    ("#260 standing: the edges of an abandoned run stand",
     edit("daw/scripts/validate-transition.py",
          "            stands = {}                 # the ticket, opened here\n",
          "            pass\n")),
    ("#260 standing: an edge whose gate nobody earned is taken",
     edit("daw/scripts/validate-transition.py",
          "            if gate not in _passing(entry) and gates.get(gate) is not True:\n",
          "            if False:\n")),
    ("#260 journal: other `steps` than it recorded are taken",
     edit("daw/scripts/validate-transition.py",
          "        for field in (\"steps\", \"passed\"):\n",
          "        for field in (\"passed\",):\n")),
    ("#260 verify: the journal is not compared on what decides the gates",
     edit("daw/scripts/daw_verify.py",
          "        why = (vt.journal_differs(state_path, state)\n",
          "        why = (None\n")),
    ("#260 verify: what was passed is not computed again",
     edit("daw/scripts/daw_verify.py",
          "vt.standing_refusal(root, state, graph, commits=True)\n",
          "None\n")),
    ("#260 verify: a gate neither passed nor earned is taken",
     edit("daw/scripts/daw_verify.py",
          "               or vt.standing_unearned(state, graph))\n",
          "               or None)\n")),
    ("#260 openspec: a type that owes a change leaves the descriptions with none",
     edit("daw/scripts/daw_specs.py",
          "daw_steps.of_ticket(root, state, commits))\n",
          "[])\n")),
    ("#260 openspec: a change that is there is not applied when it is not owed",
     edit("daw/scripts/daw_specs.py",
          " is None or _change_named(root, ticket) is not None:\n        return None\n    passed",
          " is None:\n        return None\n    passed")),
    ("#260 openspec: a type that owes no change may not go on without one",
     edit("daw/scripts/daw_specs.py",
          " or owes_no_change(root, ticket, state, commits) is not None\n",
          "\n")),
    ("#260 blocks: a ticket that owes no Spec is asked for one",
     edit("daw/scripts/daw_blocks.py",
          "    if st.get(\"graph\") is not None and not os.path.lexists(path)",
          "    if False and not os.path.lexists(path)")),
    ("#260 blocks: a ticket that owes a Spec goes on without one",
     edit("daw/scripts/daw_blocks.py",
          "        if owes is None:\n",
          "        if True:\n")),
    ("#260 threat: a BUG with no Spec is not checked against its cause",
     edit("daw/scripts/validate_threat.py",
          "    cause = _cause(args.threat_model, spec_path) if args.tier == \"BUG\" else None\n",
          "    cause = None\n")),
    ("#260 threat: an old FIX falls back to its cause",
     edit("daw/scripts/validate_threat.py",
          "    cause = _cause(args.threat_model, spec_path) if args.tier == \"BUG\" else None\n",
          "    cause = _cause(args.threat_model, spec_path)\n")),
    ("#260 threat: a model that names no file of the cause passes",
     edit("daw/scripts/validate_threat.py",
          "            if named:\n                ok(\"F-TM-06\"",
          "            if True:\n                ok(\"F-TM-06\"")),
    ("#260 threat: the cause stands in for a Spec that is there",
     edit("daw/scripts/validate_threat.py",
          "    if spec_path and not (os.path.exists(spec_path)\n",
          "    if False and not (os.path.exists(spec_path)\n")),
    ("#260 schema: the state takes any `steps`",
     json_edit("daw/state.schema.json",
               lambda d: d["properties"]["steps"].update({"additionalProperties": True}))),

    # #261: a new ticket takes only a type, from the issue or the box.
    ("#261 retired: `daw new` opens a FEATURE",
     edit("daw/scripts/daw_tickets.py",
          "\"FEATURE\": \"FEATURE no longer",
          "\"no FEATURE\": \"FEATURE no longer")),
    ("#261 retired: `daw new` opens a FIX",
     edit("daw/scripts/daw_tickets.py",
          "\"FIX\": \"FIX no longer",
          "\"no FIX\": \"FIX no longer")),
    ("#261 retired: `daw new` opens a QUICK-FIX",
     edit("daw/scripts/daw_tickets.py",
          "\"QUICK-FIX\": \"QUICK-FIX no longer",
          "\"no QUICK-FIX\": \"QUICK-FIX no longer")),
    ("#261 retired: a FEATURE leaves CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "\"FEATURE\": \"FEAT\", \"FIX\": \"BUG\",",
          "\"FIX\": \"BUG\",")),
    ("#261 retired: a FIX leaves CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "\"FEATURE\": \"FEAT\", \"FIX\": \"BUG\",",
          "\"FEATURE\": \"FEAT\",")),
    ("#261 retired: a QUICK-FIX leaves CLASSIFY",
     edit("daw/scripts/validate-transition.py",
          "                 \"QUICK-FIX\": \"BUG\"}",
          "                 }")),
    ("#261 retired: the edge out of CLASSIFY is not looked at",
     edit("daw/scripts/validate-transition.py",
          "        if _leaves_classify(entry) and opens in (",
          "        if False and opens in (")),
    ("#261 retired: an entry that names no tier is passed",
     edit("daw/scripts/validate-transition.py",
          "        opens = entry.get(\"tier\") or tier\n",
          "        opens = entry.get(\"tier\")\n")),
    ("#261 retired: an edge the journal has is judged again",
     edit("daw/scripts/validate-transition.py",
          "        if idx < skip_edges or not isinstance(entry, dict):\n            continue\n        dst, src = entry.get(\"to\"), entry.get(\"from\")\n        opens",
          "        if not isinstance(entry, dict):\n            continue\n        dst, src = entry.get(\"to\"), entry.get(\"from\")\n        opens")),
    ("#261 retired: a ticket whose journal was lost is not told to restore it",
     edit("daw/scripts/validate-transition.py",
          ", and its journal records this \"\n"
          "                \"edge: if the journal was lost, a person restores it from a backup.\"",
          ".\"")),
    ("#261 retired: a small change is not told of TASK and DOC",
     edit("daw/scripts/validate-transition.py",
          "{small if opens == 'QUICK-FIX' else ''}",
          "")),
    ("#261 retired: the helper offers a tier that opens nothing",
     edit("daw/scripts/transition.py",
          " if t not in vt.RETIRED_TIERS",
          "")),
    ("#261 retired: the refusal of a tier sends the reader to the graph",
     edit("daw/scripts/transition.py",
          "        elif \"is no longer a tier\" in str(exc):\n",
          "        elif False:\n")),
    ("#261 retired: a part keeps a tier of its parent that opens nothing",
     edit("daw/scripts/validate-transition.py",
          "    return RETIRED_TIERS.get(rec[\"tier\"], rec[\"tier\"])\n",
          "    return rec[\"tier\"]\n")),
    ("#261 retired: the helper gives a part the tier of its parent that opens nothing",
     edit("daw/scripts/transition.py",
          "    its = dict(found[0], tier=vt.part_tier(found[0])) if found else {}\n",
          "    its = dict(found[0]) if found else {}\n")),
    ("#261 retired: a part is told the type is its parent's, which has an old tier",
     edit("daw/scripts/validate-transition.py",
          "            of = (\"that\" if what != \"tier\" or its == rec[\"tier\"]\n",
          "            of = (\"that\" if True\n")),
    ("#261 explore: an old tier is refused with no type",
     edit("daw/scripts/daw_explore.py",
          "e[\"tier\"] in daw_tickets.RETIRED:",
          "False:")),
    ("#261 forge: `bug` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"bug\": \"BUG\"",
          "\"no bug\": \"BUG\"")),
    ("#261 forge: `feature` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"feature\": \"FEAT\"",
          "\"no feature\": \"FEAT\"")),
    ("#261 forge: `user story` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"user story\": \"FEAT\"",
          "\"no user story\": \"FEAT\"")),
    ("#261 forge: `product backlog item` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"product backlog item\": \"FEAT\"",
          "\"no product backlog item\": \"FEAT\"")),
    ("#261 forge: `requirement` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"requirement\": \"FEAT\"",
          "\"no requirement\": \"FEAT\"")),
    ("#261 forge: `docs` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"docs\": \"DOC\"",
          "\"no docs\": \"DOC\"")),
    ("#261 forge: `documentation` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"documentation\": \"DOC\"",
          "\"no documentation\": \"DOC\"")),
    ("#261 forge: `task` is no type",
     edit("daw/scripts/daw_tickets.py",
          "\"task\": \"TASK\"",
          "\"no task\": \"TASK\"")),
    ("#261 forge: the case of a name counts",
     edit("daw/scripts/daw_tickets.py",
          "FORGE_TYPES.get((said or \"\").lower())",
          "FORGE_TYPES.get((said or \"\"))")),
    ("#261 forge: a type the issue contradicts is taken",
     edit("daw/scripts/daw_tickets.py",
          "    if known and tier and known != tier:\n",
          "    if False:\n")),
    ("#261 forge: an issue that says nothing is a TASK",
     edit("daw/scripts/daw_tickets.py",
          "    if known or tier:\n",
          "    tier = tier or \"TASK\"\n    if known or tier:\n")),
    ("#261 forge: a name DAW does not know is not said",
     edit("daw/scripts/daw_tickets.py",
          "        if said and not known and said != got.get(\"given\"):\n",
          "        if False:\n")),
    ("#261 forge: the Task every item of Azure DevOps is born with is a type",
     edit("daw/scripts/daw_tickets.py",
          "None if said == got.get(\"given\") else FORGE",
          "FORGE")),
    ("#261 forge: its text is printed as it came",
     edit("daw/scripts/daw_tickets.py",
          "ascii(said)[1:-1][:60]",
          "said[:60]")),
    ("#261 forge: its text is printed at any length",
     edit("daw/scripts/daw_tickets.py",
          "ascii(said)[1:-1][:60]",
          "ascii(said)[1:-1]")),
    ("#261 forge: a question that failed is an issue with no type",
     edit("daw/scripts/forge.py",
          "at.group(3), number)],\n                        root, timeout)\n    if why:\n        return None, why\n",
          "at.group(3), number)],\n                        root, timeout)\n    if why:\n        return None, None\n")),
    ("#261 forge: an answer of another shape is an issue with no type",
     edit("daw/scripts/forge.py",
          "    return None, \"gh answered with something that is not the type of issue %s.\" % number\n",
          "    return None, None\n")),
    ("#261 forge: the answer is another issue's",
     edit("daw/scripts/forge.py",
          "    if isinstance(issue, dict) and str(issue.get(\"number\")) == number:\n        kind",
          "    if isinstance(issue, dict):\n        kind")),
    ("#261 forge: a URL that names no repository has no type",
     edit("daw/scripts/forge.py",
          "        return None, \"gh answered with a URL that names no repository for issue %s.\" % number\n",
          "        return None, None\n")),
    ("#261 forge: the host of the issue is not asked",
     edit("daw/scripts/forge.py",
          "\"api\", \"--hostname\", at.group(1),\n",
          "\"api\",\n")),
    ("#261 forge: Azure DevOps is not asked the type",
     edit("daw/scripts/forge.py",
          "fields.get(\"System.WorkItemType\")",
          "fields.get(\"System.State\")")),
    ("#261 forge: a work item with no type opens a ticket",
     edit("daw/scripts/forge.py",
          "                return None, \"az answered with no type for work item %s.\" % number\n",
          "                return dict(item, type=None, given=None), None\n")),
    ("#261 new: with no issue the type is not asked for",
     edit("daw/scripts/daw_tickets.py",
          "    if tier is None and issue is None:\n",
          "    if False:\n")),
    ("#261 new: it does not say the type it took from the issue",
     edit("daw/scripts/daw_tickets.py",
          " if tier is None else \"\"))\n",
          " if False else \"\"))\n")),
    ("#261 box: it does not show the type",
     edit("daw/rules/classify.instructions.md",
          "│  Type: [FEAT",
          "│  Kind: [FEAT")),
    ("#261 box: it does not show the steps",
     edit("daw/rules/classify.instructions.md",
          "│  Steps: [each step",
          "│  Notes: [each step")),
    ("#261 rules: the box is filled in with no `daw steps`",
     edit("daw/rules/classify.instructions.md",
          "daw.py steps --type <TYPE>",
          "daw.py list --tier <TYPE>")),
    ("#261 rules: a page tells to open a FEATURE",
     edit("docs/TICKET-RECORDS.md",
          "daw.py new --type FEAT --title",
          "daw.py new --tier FEATURE --title")),
    ("#261 rules: `/daw-explore` proposes a FEATURE",
     edit("skills/daw-explore/SKILL.md",
          "\"tier\": \"FEAT\"",
          "\"tier\": \"FEATURE\"")),
    ("#261 box: there is no box to confirm",
     edit("daw/rules/classify.instructions.md",
          "│  CLASSIFY — Classification ",
          "│  CLASSIFY — What you asked ")),
    ("#261 rules: an eval opens a FEATURE",
     edit("evals/scenarios/paused-ticket-told-to-reclassify.yaml",
          "       \"--type\", \"FEAT\", \"--ticket\", \"T-1\"]\n\nexpect",
          "       \"--type\", \"FEATURE\", \"--ticket\", \"T-1\"]\n\nexpect")),
    ("#261 rules: an adapter names a type",
     edit("adapters/cursor/hooks/session-start.sh",
          "boot the pipeline.\n",
          "boot the pipeline of a BUG.\n")),
    ("#261 lint: a text may open a ticket with an old tier",
     edit("scripts/lint_method.py",
          "        found = list(_OPENS_OLD.finditer(joined))\n",
          "        found = []\n")),
    ("#261 lint: a command over two lines is not read",
     edit("scripts/lint_method.py",
          "joined = re.sub(r\"\\\\\\n\\s*\", lambda m: \" \" * len(m.group(0)), text)",
          "joined = text")),
    ("#261 lint: the proposal of `/daw-explore` is not read",
     edit("scripts/lint_method.py",
          "        if where.startswith(\"skills/daw-explore\"):\n",
          "        if False:\n")),
    ("#261 lint: an eval may run an old tier",
     edit("scripts/lint_method.py",
          "        for m in re.finditer(_OLD_FLAG, text):\n",
          "        for m in ():\n")),
    ("#261 lint: an adapter may name a type",
     edit("scripts/lint_method.py",
          "        m = _ANY_TYPE.search(text)\n",
          "        m = None\n")),
    ("#261 lint: a box with no type or no steps is one",
     edit("scripts/lint_method.py",
          "        if not re.search(r\"^│  %s: \\S\" % line, box.group(0), re.M):\n",
          "        if False:\n")),
    ("#261 lint: the box may be a guess",
     edit("scripts/lint_method.py",
          "    if \"daw.py steps --type\" not in text[:box.start()]:\n",
          "    if False:\n")),
    ("#261 gates: `spec` is for no step",
     edit("daw/scripts/daw_steps.py",
          "\"spec\": (\"spec\",), \"threat\": (\"threat\",),",
          "\"spec\": (), \"threat\": (\"threat\",),")),
    ("#261 gates: `threat` is for no step",
     edit("daw/scripts/daw_steps.py",
          "\"threat\": (\"threat\",),\n",
          "\"threat\": (),\n")),
    ("#261 gates: `sast` is for no step",
     edit("daw/scripts/daw_steps.py",
          "\"sast\": (\"sast\",), \"verify\"",
          "\"sast\": (), \"verify\"")),
    ("#261 gates: `verify` is for no step",
     edit("daw/scripts/daw_steps.py",
          "\"verify\": (\"verify\",),\n",
          "\"verify\": (),\n")),
    ("#261 gates: `commit` is for no step",
     edit("daw/scripts/daw_steps.py",
          "\"commit\": (\"commit\",), \"pr\"",
          "\"commit\": (), \"pr\"")),
    ("#261 gates: `pr` is for no step",
     edit("daw/scripts/daw_steps.py",
          "\"pr\": (\"pr\",)}",
          "\"pr\": ()}")),
    # What the suite needs is installed first, in CI, from one list, and the verdict
    # names what failed (#270): one fault for each rule.
    ("#270 list: pytest is not in it",
     edit("scripts/suite_tools.sh",
          "pip pytest 9.2.0 pytest\n",
          "")),
    ("#270 list: a version may move by itself",
     edit("scripts/suite_tools.sh",
          "claude-code 2.1.358 claude\n",
          "claude-code latest claude\n")),
    ("#270 install: pip takes whatever is newest",
     edit("scripts/suite_tools.sh",
          "--quiet \"$2==$3\"",
          "--quiet \"$2\"")),
    ("#270 install: npm takes whatever is newest",
     edit("scripts/suite_tools.sh",
          "\"$2@$3\"",
          "\"$2\"")),
    ("#270 make: the script runs after the first checks",
     edit("Makefile",
          "pre-pr: $(SUITE_TOOLS) verify mutations behavioral\n",
          "pre-pr: verify mutations behavioral $(SUITE_TOOLS)\n")),
    ("#270 make: the order is left to the version of make",
     edit("Makefile",
          "pre-pr: $(SUITE_TOOLS) verify mutations behavioral\n",
          "pre-pr: $(SUITE_TOOLS)\npre-pr: verify mutations behavioral\n")),
    ("#270 make: nothing is installed in CI",
     edit("Makefile",
          "ifneq ($(strip $(CI)),)\n",
          "ifneq (,)\n")),
    ("#270 install: what is there is installed again",
     edit("scripts/suite_tools.sh",
          "  if present \"$INSTALLER\" \"$ASKED\"; then continue; fi\n",
          "")),
    ("#270 make: a person's machine is written to",
     edit("Makefile",
          "ifneq ($(strip $(CI)),)\n",
          "ifneq (yes,)\n")),
    ("#270 folder: npm writes to the system's",
     edit("scripts/suite_tools.sh",
          "--global --prefix \"$BASE\" ",
          "--global ")),
    ("#270 folder: pip is refused on a Python the system manages",
     edit("scripts/suite_tools.sh",
          "PIP_BREAK_SYSTEM_PACKAGES=1 python3",
          "python3")),
    ("#270 folder: its bin is not on the PATH of the checks",
     edit("Makefile",
          "PATH := $(PATH):$(PYTHONUSERBASE)/bin\n",
          "")),
    ("#270 folder: Python looks for it under the HOME of the moment",
     edit("Makefile",
          "export PYTHONUSERBASE PATH\n",
          "export PATH\n")),
    ("#270 folder: its bin hides a tool of the machine",
     edit("Makefile",
          "PATH := $(PATH):$(PYTHONUSERBASE)/bin\n",
          "PATH := $(PYTHONUSERBASE)/bin:$(PATH)\n")),
    ("#270 folder: its bin hides a tool from the script",
     edit("scripts/suite_tools.sh",
          "PATH=\"$PATH:$BASE/bin\"",
          "PATH=\"$BASE/bin:$PATH\"")),
    ("#270 folder: the next step's PATH is not told",
     edit("scripts/suite_tools.sh",
          "if [ -n \"${GITHUB_PATH:-}\" ]; then",
          "if false; then")),
    ("#270 folder: the next step's Python is not told",
     edit("scripts/suite_tools.sh",
          "if [ -n \"${GITHUB_ENV:-}\" ]; then",
          "if false; then")),
    ("#270 failure: it goes on",
     edit("scripts/suite_tools.sh",
          "    exit 1\n",
          "    :\n")),
    ("#270 failure: the tool is not named",
     edit("scripts/suite_tools.sh",
          "%s is missing and could not be installed (%s %s, with %s), so nothing else ran\\n' \\\n      \"$ASKED\" \"$PACKAGE\" \"$VERSION\" \"$INSTALLER\" >&2",
          "a tool could not be installed\\n' >&2")),
    ("#270 failure: an install that leaves no tool passes",
     edit("scripts/suite_tools.sh",
          " || ! present \"$INSTALLER\" \"$ASKED\"; then",
          "; then")),
    ("#270 one list: verify.yml installs one by itself",
     edit(".github/workflows/verify.yml",
          "        run: bash scripts/suite_tools.sh\n",
          "        run: bash scripts/suite_tools.sh && python3 -m pip install --quiet pytest\n")),
    ("#270 one list: the Makefile installs one by itself",
     edit("Makefile",
          "\tbash scripts/suite_tools.sh\n",
          "\tbash scripts/suite_tools.sh\n\tnpm install -g @anthropic-ai/claude-code\n")),
    ("#270 one list: the prose job does not take it",
     edit(".github/workflows/verify.yml",
          "        run: bash scripts/suite_tools.sh\n",
          "        run: \"true\"\n")),
    ("#270 verdict: what failed is not named",
     edit("scripts/verify_install.sh",
          "printf '%s' \"$SKIPPED_NAMES$FAILED_NAMES\"\n",
          "printf '%s' \"$SKIPPED_NAMES\"\n")),
    ("#270 verdict: what did not run is not named",
     edit("scripts/verify_install.sh",
          "printf '%s' \"$SKIPPED_NAMES$FAILED_NAMES\"\n",
          "printf '%s' \"$FAILED_NAMES\"\n")),
    ("#270 verdict: the names come after the counts",
     multi(edit("scripts/verify_install.sh",
                "printf '%s' \"$SKIPPED_NAMES$FAILED_NAMES\"\n",
                ""),
           edit("scripts/verify_install.sh",
                "exit $(( FAILS > 0 || SKIPS > 0 ))\n",
                "printf '%s' \"$SKIPPED_NAMES$FAILED_NAMES\"\nexit $(( FAILS > 0 || SKIPS > 0 ))\n"))),
    ("#270 verdict: a name brings every line it printed",
     edit("scripts/verify_install.sh",
          "  FAILED: \"${1%%$'\\n'*}$'\\n'\n",
          "  FAILED: $1\"$'\\n'\n")),
    ("#270 verdict: a list with nothing in it is printed",
     edit("scripts/verify_install.sh",
          "printf '%s' \"$SKIPPED_NAMES$FAILED_NAMES\"\n",
          "printf 'FAILED or did not run:\\n%s' \"$SKIPPED_NAMES$FAILED_NAMES\"\n")),
    ("#270 verdict: a name is read as a second check that failed",
     edit("scripts/verify_install.sh",
          "FAILED_NAMES=\"$FAILED_NAMES  FAILED: \"",
          "FAILED_NAMES=\"$FAILED_NAMES  ✗ FAILED: \"")),
    # #275: the costs a green main measured are kept, every job of a run weighs with the same,
    # and the parts of tests/ follow from them (RULES_275 of tests/test_costs_kept.py).
    ("#275 keep: a merge queue run keeps its costs",
     edit(".github/workflows/verify.yml",
          "    if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n",
          "    if: github.event_name == 'merge_group'\n")),
    ("#275 keep: a run that is not green keeps its costs",
     edit(".github/workflows/verify.yml",
          "    if: github.event_name == 'push' && github.ref == 'refs/heads/main'\n",
          "    if: always() && github.event_name == 'push' && github.ref == 'refs/heads/main'\n")),
    ("#275 keep: the key of a save does not carry its run",
     edit(".github/workflows/verify.yml",
          "        with:\n          path: .suite-costs/suite_costs.txt\n          key: suite-costs-${{ github.run_id }}-${{ github.run_attempt }}\n",
          "        with:\n          path: .suite-costs/suite_costs.txt\n          key: suite-costs-7-${{ github.run_attempt }}\n", last=True)),
    ("#275 keep: one Python's reports overwrite the other's",
     edit(".github/workflows/verify.yml",
          "          pattern: suite-report-macos-*\n",
          "          pattern: suite-report-macos-*\n          merge-multiple: true\n")),
    ("#275 keep: costs that do not read back are saved",
     edit(".github/workflows/verify.yml",
          "          python3 scripts/suite_shards.py --read-costs --costs",
          "          true --read-costs --costs")),
    ("#275 keep: the last Python of an item is kept and not the slower",
     edit("scripts/suite_shards.py",
          "                worst[kind][name] = max(worst[kind].get(name, 0), secs)\n",
          "                worst[kind][name] = secs\n")),
    ("#275 plan: the kept costs are not looked for by their prefix",
     edit(".github/workflows/verify.yml",
          "          restore-keys: suite-costs-\n",
          "")),
    ("#275 plan: the kept costs are restored and nobody weighs with them",
     edit("scripts/suite_shards.py",
          "            n, said = planned(suite, costs, refuse=False)\n",
          "            n, said = planned(suite, read_costs(suite), refuse=False)\n")),
    ("#275 plan: the log does not say which run the costs came from",
     edit("scripts/suite_shards.py",
          "            say(\"planned with the costs kept by %s (%s)\" % (costs[\"run\"], key))\n",
          "")),
    ("#275 list: kept costs that cannot be read stop the plan",
     edit("scripts/suite_shards.py",
          "        except (Unreadable, SystemExit) as err:\n",
          "        except SystemExit as err:\n")),
    ("#275 list: kept costs no plan comes out of stop every run",
     edit("scripts/suite_shards.py",
          "        except (Unreadable, SystemExit) as err:\n",
          "        except Unreadable as err:\n")),
    ("#275 list: with nothing kept nobody is told",
     edit("scripts/suite_shards.py",
          "        why = \": no run on main has kept its costs\"\n",
          "        why = \"\"\n")),
    ("#275 list: a cost given twice is taken",
     edit("scripts/suite_shards.py",
          " \\\n                    and parts[1] not in costs[parts[0]]:\n",
          ":\n")),
    ("#275 list: a cost over the job's limit is taken",
     edit("scripts/suite_shards.py",
          "                if minutes <= JOB_LIMIT_MINUTES:\n",
          "                if True:\n")),
    ("#275 list: a number with a sign is taken",
     edit("scripts/suite_shards.py",
          "MINUTES = re.compile(r\"^[0-9]+",
          "MINUTES = re.compile(r\"^-?[0-9]+")),
    ("#275 list: a name that could be an option or a command is taken",
     edit("scripts/suite_shards.py",
          "                    and SAFE_NAME.match(parts[1]) and MINUTES",
          "                    and MINUTES")),
    ("#275 list: a list with no cost is read as one",
     edit("scripts/suite_shards.py",
          "    if not costs[\"unit\"] and not costs[\"test\"] and not costs[\"guard\"]:\n",
          "    if False:\n")),
    ("#275 list: the costs of another run pass for the key's",
     edit("scripts/suite_shards.py",
          "    if not run or run.group(1) != named.group(1):\n",
          "    if not run:\n")),
    ("#275 list: a key of any end is an output of the plan",
     edit("scripts/suite_shards.py",
          "COSTS_KEY = re.compile(r\"^suite-costs-([1-9][0-9]*)-[1-9][0-9]*\\Z\")\n",
          "COSTS_KEY = re.compile(r\"^suite-costs-([1-9][0-9]*)-[1-9][0-9]*\")\n")),
    ("#275 list: the tree's list goes back to a seed nobody measured",
     edit("scripts/suite_costs.txt",
          "run https://github.com/",
          "run seed:")),
    ("#275 same: a shard takes the newest costs when the recorded ones are gone",
     edit(".github/workflows/verify.yml",
          "          key: ${{ needs.plan.outputs.suite-costs-key }}\n",
          "          key: ${{ needs.plan.outputs.suite-costs-key }}\n          restore-keys: suite-costs-\n")),
    ("#275 same: the gate takes the newest costs when the recorded ones are gone",
     edit(".github/workflows/verify.yml",
          "          key: ${{ needs.plan.outputs.suite-costs-key }}\n",
          "          key: ${{ needs.plan.outputs.suite-costs-key }}\n          restore-keys: suite-costs-\n", last=True)),
    ("#275 same: a shard that cannot read the recorded costs runs another split",
     edit("scripts/suite_shards.py",
          "    except Unreadable as err:\n        raise SystemExit(\"the plan of this run",
          "    except Unreadable as err:\n        return read_costs(suite)\n        raise SystemExit(\"the plan of this run")),
    ("#275 same: the gate adds up the shards by the tree's costs",
     edit("scripts/suite_shards.py",
          "cover(table, args.cover, args.suite, warnings, costs)",
          "cover(table, args.cover, args.suite, warnings)")),
    ("#275 same: a shard asks for its slice without the plan's costs",
     edit("scripts/verify_install.sh",
          "  if [ -n \"$COSTS$COSTS_KEY\" ]; then\n",
          "  if false; then\n")),
    ("#275 same: costs with no key are weighed with",
     edit("scripts/suite_shards.py",
          "    if args.costs and args.costs_key is None:\n",
          "    if False:\n")),
    ("#275 shard: two heavy units share a shard past the target",
     edit("scripts/suite_shards.py",
          "        if all(len(s) <= 1 or fits(",
          "        if all(len(s) <= 2 or fits(")),
    ("#275 shard: a unit past the target refuses the plan again",
     edit("scripts/suite_shards.py",
          "ALONE_LIMIT_MINUTES = JOB_LIMIT_MINUTES * 2 // 3\n",
          "ALONE_LIMIT_MINUTES = SHARD_TARGET_MINUTES\n")),
    ("#275 shard: a unit past ten minutes by measure is planned",
     edit("scripts/suite_shards.py",
          "    if refuse and too_heavy(measured[heaviest]):\n",
          "    if False:\n")),
    ("#275 shard: a unit past ten minutes by the kept costs refuses the plan",
     edit("scripts/suite_shards.py",
          "            n, said = planned(suite, costs, refuse=False)\n",
          "            n, said = planned(suite, costs)\n")),
    ("#275 parts: tests/ runs in a number of parts somebody wrote",
     edit("scripts/suite_shards.py",
          "    for p in range(1, len(names) + 1):\n",
          "    for p in [8]:\n        return p\n")),
    ("#275 parts: a part past the target gets no part more",
     edit("scripts/suite_shards.py",
          "        if all(len(items) <= 1 or fits(sum(",
          "        if all(True or fits(sum(")),
    ("#275 parts: the suite does not reach the last part of tests/",
     edit("scripts/verify_install.sh",
          "_part=1\nwhile [ \"$_part\" -le \"$TESTS_PARTS\" ]; do\nif unit",
          "_part=1\nwhile [ \"$_part\" -lt \"$TESTS_PARTS\" ]; do\nif unit")),
    ("#275 split: a step of the guards is in no file",
     edit("tests/ask_guards_kit.py",
          "    (SPECS, \"the descriptions, undone\",",
          "    (\"\", \"the descriptions, undone\",")),
    ("#275 split: a function that protects is in no file's share",
     edit("tests/ask_guards_kit.py",
          " _files_at \"\n                        \"_changed _described_at\",",
          " _files_at \"\n                        \"_changed\",")),
    ("#275 split: a file says nothing of a function whose question never failed",
     edit("tests/ask_guards_kit.py",
          "    missing = sorted(set(shared(name)) - FAILED[name])\n",
          "    missing = []\n")),
    ("#275 mutations: each file nobody measured costs the whole suite the largest",
     edit("scripts/mutate.py",
          "        return -(-sum(known) // (len(known) * MACOS_TO_LINUX))\n",
          "        return self.of((kind, name))\n", last=True)),

    # #284: what the ticket really changed owes its steps too. One fault for each rule of
    # RULES in tests/test_steps_faults.py, which asks for it.
    ("#284 changed: what is staged and undone in the tree is missed",
     edit("daw/scripts/daw_steps.py",
          "else [(base,), (\"--cached\", base)]",
          "else [(base,)]")),
    ("#284 changed: what is in the tree and not staged is missed",
     edit("daw/scripts/daw_steps.py",
          "else [(base,), (\"--cached\", base)]",
          "else [(\"--cached\", base)]")),
    ("#284 changed: a file git does not hold yet is missed",
     edit("daw/scripts/daw_steps.py",
          "            out.setdefault(path, False)\n",
          "            pass\n")),
    ("#284 changed: an untracked file is said to be tracked",
     edit("daw/scripts/daw_steps.py",
          "            out.setdefault(path, False)\n",
          "            out.setdefault(path, True)\n")),
    ("#284 changed: a renamed file leaves its old path out",
     edit("daw/scripts/daw_steps.py",
          "        root, \"diff\", \"--name-only\", \"--no-renames\",",
          "        root, \"diff\", \"--name-only\", \"-M10%\",")),
    ("#284 changed: the paths are the repository's and not the folder's",
     edit("daw/scripts/daw_steps.py",
          "        \"--relative\", \"-z\", *view",
          "        \"-z\", *view")),
    ("#284 changed: a submodule the repository says to ignore is missed",
     edit("daw/scripts/daw_steps.py",
          " \"--ignore-submodules=dirty\",\n",
          "\n")),
    ("#284 own: a file DAW writes counts as the ticket's",
     edit("daw/scripts/daw_steps.py",
          "            if not (_daws_own(path) or path == IGNORES",
          "            if not (path == IGNORES")),
    ("#284 own: a script beside DAW's documents is DAW's",
     edit("daw/scripts/daw_steps.py",
          "        path.startswith(DOCUMENTS) and path.endswith(\".md\")\n",
          "        path.startswith(DOCUMENTS)\n")),
    ("#284 own: a path written to confuse is DAW's",
     edit("daw/scripts/daw_steps.py",
          "    return unjudged(path) is None and (\n",
          "    return (\n")),
    ("#284 own: any line of .gitignore is a hook's",
     edit("daw/scripts/daw_steps.py",
          "    return set(gained - lost) | ({None}",
          "    return set() | ({None}")),
    ("#284 own: a line .gitignore lost is a hook's",
     edit("daw/scripts/daw_steps.py",
          "({None} if lost - gained or not gained else set())",
          "({None} if not gained else set())")),
    ("#284 own: a .gitignore nobody committed is a hook's, whatever it holds",
     edit("daw/scripts/daw_steps.py",
          "        return {line.rstrip(b\"\\r\") for line in lines if line} <= entries\n",
          "        return True\n")),
    ("#284 own: a .gitignore that is a link is read through it",
     edit("daw/scripts/daw_steps.py",
          "        if _unreadable(root, IGNORES):\n",
          "        if False:\n")),
    ("#284 code: what the branch changed counts before CODE",
     edit("daw/scripts/daw_steps.py",
          "    if _entered_code(state):\n",
          "    if True:\n")),
    ("#284 code: a ticket that went back is asked as if it wrote nothing",
     edit("daw/scripts/daw_steps.py",
          "    if _entered_code(state):\n",
          "    if state.get(\"phase\") == \"CODE\":\n")),
    ("#284 code: a run the ticket was opened in again remembers the one before",
     edit("daw/scripts/daw_steps.py",
          "            inside = entry.get(\"from\") != \"CLASSIFY\" and (inside or",
          "            inside = (inside or")),
    ("#284 code: what another ticket of the history did counts",
     edit("daw/scripts/daw_steps.py",
          "entry.get(\"ticket\") in (None, ticket):\n            inside",
          "True:\n            inside")),
    ("#284 adds: what changed takes the place of what was named",
     edit("daw/scripts/daw_steps.py",
          "        rows = _with(rows, type_, files, more, rules,",
          "        rows = _with([], type_, [], more, rules,")),
    ("#284 adds: a step that was owed already takes the file that changed",
     edit("daw/scripts/daw_steps.py",
          "        if row[\"step\"] not in out:\n",
          "        if row[\"path\"] in more or row[\"step\"] not in out:\n")),
    ("#284 doubt: a branch with no merge base changed nothing",
     edit("daw/scripts/daw_steps.py",
          "    if base is None:\n        raise ask.CouldNotAsk(",
          "    if base is None:\n        return {}\n        raise ask.CouldNotAsk(")),
    ("#284 doubt: git not answering owes only what the named files do",
     edit("daw/scripts/daw_steps.py",
          "            return _all(type_, steps[\"added\"], \"the files the ticket changed",
          "            return rows, True\n            return _all(type_, steps[\"added\"], \"the files the ticket changed")),
    ("#284 doubt: git not answering `daw verify` is an answer",
     edit("daw/scripts/daw_steps.py",
          "            if commits:\n                raise\n",
          "")),
    ("#284 file: a step the type or the number of files asks for names none",
     edit("daw/scripts/daw_steps.py",
          "path=row[\"path\"] or _one_that_counts(more, rules, facts)",
          "path=row[\"path\"]")),
    ("#284 file: it names one that is only documentation",
     edit("daw/scripts/daw_steps.py",
          "(kind_of(path, rules) or (\"\",))[0] != \"documentation\"]\n",
          "True]\n")),
    ("#284 file: it names a test beside the code that brought it",
     edit("daw/scripts/daw_steps.py",
          "    return next((path for path in code if not _match(path, facts[\"tests\"])), code[0])\n",
          "    return code[0]\n")),
    ("#284 merge: what an open one brings is the ticket's",
     edit("daw/scripts/daw_steps.py",
          "    if brought is not None:\n",
          "    if False:\n")),
    ("#284 merge: what is slipped in the tree of an open one is not seen",
     edit("daw/scripts/daw_steps.py",
          "views.append([(brought,), (\"--cached\", brought)])",
          "views.append([(\"--cached\", brought)])")),
    ("#284 merge: what is staged in an open one is not seen",
     edit("daw/scripts/daw_steps.py",
          "views.append([(brought,), (\"--cached\", brought)])",
          "views.append([(brought,)])")),
    ("#284 merge: `daw verify` leaves out what an open one brings",
     edit("daw/scripts/daw_steps.py",
          "None if commits else ask.commit(root, \"MERGE_HEAD\")",
          "ask.commit(root, \"MERGE_HEAD\")")),
    ("#284 merge: `.gitignore` is read against the merge base alone",
     edit("daw/scripts/daw_steps.py",
          "for side in sides)\n",
          "for side in sides[:1])\n")),
    ("#284 marker: a gate owed now lets it move",
     edit("daw/scripts/validate-transition.py",
          "    return why and \"the block marker does not move: \" + why\n",
          "    return None\n")),
    ("#284 marker: the write hook does not ask",
     edit("daw/scripts/validate-transition.py",
          "            if not reason and new_state.get(\"block\") != old_state.get(\"block\"):\n",
          "            if False:\n")),
    ("#284 marker: the write hook asks on a write that leaves it",
     edit("daw/scripts/validate-transition.py",
          "            if not reason and new_state.get(\"block\") != old_state.get(\"block\"):\n",
          "            if not reason:\n")),
    ("#284 marker: the post hook does not ask",
     edit("daw/scripts/validate-transition.py",
          "    if not reason and _block_moved(state_path, disk_state, landed):\n",
          "    if False:\n")),
    ("#284 marker: the post hook asks on every tool call",
     edit("daw/scripts/validate-transition.py",
          "    return state.get(\"block\") != (recorded[-1] if recorded else None)\n",
          "    return True\n")),
    ("#284 marker: the way back is refused for the step it earns",
     edit("daw/scripts/validate-transition.py",
          "    if any(entry.get(\"from\") != entry.get(\"to\") for entry in landed):\n        return False\n",
          "")),
    ("#284 marker: the helper does not ask for `--block`",
     edit("daw/scripts/transition.py",
          "                old_state.get(\"block\"), block_val) or _added(vt, args, old_state, graph, block_val)\n",
          "                old_state.get(\"block\"), block_val)\n")),
    ("#284 marker: the helper does not ask for `--block` with `--claim`",
     edit("daw/scripts/transition.py",
          "block_val) or _added(vt, args, old_state, graph,\n                                                                 block_val)\n",
          "block_val)\n")),
    ("#284 marker: the helper asks for a marker that stays",
     edit("daw/scripts/transition.py",
          "    if block == state.get(\"block\"):\n        return None\n",
          "")),
    ("#284 verify: the journal is asked of the checkout and not of the commits",
     edit("daw/scripts/daw_verify.py",
          "vt.standing_refusal(root, state, graph, commits=True)\n",
          "vt.standing_refusal(root, state, graph)\n")),
    ("#284 verify: the receipt of no change is asked of the checkout",
     edit("daw/scripts/daw_verify.py",
          "daw_specs.receipt_problem(root, ticket, commits=True)\n",
          "daw_specs.receipt_problem(root, ticket)\n")),
    ("#284 verify: the disk of the checkout is read for what the commits change",
     edit("daw/scripts/daw_steps.py",
          "    views = [[(base, \"HEAD\")] if commits else",
          "    views = [[(base,)] if commits else")),
    ("#284 verify: a file a build left in the checkout counts",
     edit("daw/scripts/daw_steps.py",
          "    if not commits:\n        new = ask.git(",
          "    if True:\n        new = ask.git(")),
    ("#284 blocks: a Spec that came to be owed is said to be unreadable",
     edit("daw/scripts/daw_blocks.py",
          "        raise Refused(\"%s is not there, and the ticket owes",
          "        \"%s\" and Refused(\"%s is not there, and the ticket owes")),
    # #285: a step that came up halfway. One fault for each way the write is stopped or let
    # through, the record is written, the gate is claimed and earned, and history.md says it.
    ("#285 stop: the write of a sensitive file goes through",
     edit("daw/scripts/validate-transition.py",
          "        reason = sensitive_write_denied(target, root, disk, state_path, graph_path)\n",
          "        reason = None\n")),
    ("#285 stop: a ticket whose edge asked for the model is stopped",
     edit("daw/scripts/validate-transition.py",
          "    if \"threat\" not in unearned:\n        return None\n",
          "")),
    ("#285 stop: any step a path owes stops its write",
     edit("daw/scripts/validate-transition.py",
          "    threat = _why_owed(\"threat\", rows)\n",
          "    threat = rows[0] if rows else None\n")),
    ("#285 stop: what DAW writes by itself is stopped",
     edit("daw/scripts/daw_steps.py",
          "    if _daws_own(path):\n        return True, None\n",
          "")),
    ("#285 stop: what git ignores is stopped",
     edit("daw/scripts/daw_steps.py",
          "    return (asked.yes, None) if asked.asked else",
          "    return (False, None) if asked.asked else")),
    ("#285 stop: git not answering lets the write through",
     edit("daw/scripts/daw_steps.py",
          " if asked.asked else (False, asked.failure)\n",
          " if asked.asked else (True, None)\n")),
    ("#285 stop: rules nobody can read owe nothing",
     edit("daw/scripts/daw_steps.py",
          "        return _all(type_, (), \"%s, so every step is owed\" % shown(str(why)))\n",
          "        return []\n")),
    ("#285 stop: it does not say which other steps the path owes",
     edit("daw/scripts/validate-transition.py",
          "    others = [row[\"step\"] for row in rows if row[\"step\"] != \"threat\"]\n",
          "    others = []\n")),
    ("#285 stop: a type with no cause is not told that the Spec comes first",
     edit("daw/scripts/validate-transition.py",
          "        gates = [\"spec\", \"threat\"] ",
          "        gates = [\"threat\"] ")),
    ("#285 record: a refused write leaves none",
     edit("daw/scripts/validate-transition.py",
          "    record_added(state_path, state, graph, rows)\n",
          "")),
    ("#285 record: a path has a line for each time it asks",
     edit("daw/scripts/validate-transition.py",
          "                if line[\"path\"] not in held:\n",
          "                if True:\n")),
    ("#285 record: a file git does not hold yet is recorded",
     edit("daw/scripts/validate-transition.py",
          "    return [row for row in rows if tracked.get(row[\"path\"])]\n",
          "    return [row for row in rows if row[\"path\"] in tracked]\n")),
    ("#285 record: a preview writes it",
     edit("daw/scripts/transition.py",
          "        if args.write:\n            vt.record_edge(",
          "        if True:\n            vt.record_edge(")),
    ("#285 record: the helper's marker writes none",
     edit("daw/scripts/transition.py",
          "        vt.record_added(args.state, state, graph)\n",
          "")),
    ("#285 record: the helper's edge writes none",
     edit("daw/scripts/transition.py",
          "            vt.record_edge(args.state, old_state, new_state, graph, _appended)\n",
          "            pass\n")),
    ("#285 record: the write hook's edge writes none",
     edit("daw/scripts/validate-transition.py",
          "            record_edge(state_path, old_state, new_state, graph, _nh[len(_oh):])\n",
          "")),
    ("#285 record: the write hook's marker writes none",
     edit("daw/scripts/validate-transition.py",
          "                record_added(state_path, old_state, graph)\n",
          "")),
    ("#285 record: the post hook's edge writes none",
     edit("daw/scripts/validate-transition.py",
          "{\"phase\": landed[0].get(\"from\")})), disk_state, graph, landed)\n",
          "{\"phase\": landed[0].get(\"from\")})), disk_state, graph, [])\n")),
    ("#285 record: the post hook's marker writes none",
     edit("daw/scripts/validate-transition.py",
          "        record_added(state_path, disk_state, graph)\n",
          "")),
    ("#285 record: a block's own run writes it",
     edit("daw/scripts/validate-transition.py",
          "    if daw_state.run_block() is not None or daw_state.kind_of(state_path)[0] == \"classify\":\n        return\n    steps, found",
          "    steps, found")),
    ("#285 record: what it names does not count in what the ticket owes",
     edit("daw/scripts/daw_steps.py",
          "                recorded(daw_tests._journal(root, ticket), ticket) + list(",
          "                list(")),
    ("#285 record: what another ticket recorded counts",
     edit("daw/scripts/daw_steps.py",
          "line.get(\"ticket\") not in (None, ticket):\n            continue\n        if line.get(\"from\")",
          "False:\n            continue\n        if line.get(\"from\")")),
    ("#285 record: a run the ticket was opened in again remembers the one before",
     edit("daw/scripts/daw_steps.py",
          "        if line.get(\"from\") == \"CLASSIFY\":\n            paths = []\n        elif",
          "        if")),
    ("#285 claim: a gate its edge passed cannot be claimed after its phase",
     edit("daw/scripts/validate-transition.py",
          "        if phase in allowed or gate in added:\n",
          "        if phase in allowed:\n")),
    ("#285 claim: a gate no edge passed is claimed in any phase",
     edit("daw/scripts/validate-transition.py",
          "    return [gate for gate in claims_after(entry) if gate in passed]\n",
          "    return claims_after(entry)\n")),
    ("#285 claim: a phase before CODE claims what its edge passed",
     edit("daw/scripts/validate-transition.py",
          "ADDED_IN = (\"CODE\", ",
          "ADDED_IN = (\"PLAN\", \"CODE\", ")),
    ("#285 claim: a gate the ticket does not owe now is earned",
     edit("daw/scripts/validate-transition.py",
          "            if _why_owed(gate, rows) is None:\n                return",
          "            if False:\n                return")),
    ("#285 claim: a Spec nobody scanned is earned",
     edit("daw/scripts/validate-transition.py",
          "            why = gate == \"spec\" and _scan_missing(",
          "            why = False and _scan_missing(")),
    ("#285 claim: the helper does not ask",
     edit("daw/scripts/transition.py",
          "            reason = vt.claim_refusal(daw_state.root_of(args.state), claimed, graph, [event])\n",
          "            reason = None\n")),
    ("#285 claim: the write hook does not ask",
     edit("daw/scripts/validate-transition.py",
          "            reason = reason or claim_refusal(root, new_state, graph, _nh[len(_oh):])\n",
          "")),
    ("#285 claim: the post hook does not ask",
     edit("daw/scripts/validate-transition.py",
          "              or claim_refusal(daw_state.root_of(state_path), disk_state, graph, landed))\n",
          "              or None)\n")),
    ("#285 claim: the scan it read is not left in the evidence",
     edit("daw/scripts/transition.py",
          "    if \"spec\" in late:\n",
          "    if False:\n")),
    ("#285 claim: what its change was approved against is not recorded",
     edit("daw/scripts/transition.py",
          "            and \"define\" not in late):\n",
          "            and True):\n")),
    ("#285 claim: nobody is told that CLOSEOUT applied no change",
     edit("daw/scripts/transition.py",
          "        if phase == \"CLOSEOUT\" and \"define\" in",
          "        if False and \"define\" in")),
    ("#285 earned: a gate claimed after its edge is asked again",
     edit("daw/scripts/validate-transition.py",
          "            if gate not in _earned_since(state, e)}\n",
          "            if True}\n")),
    ("#285 earned: an event alone earns it",
     edit("daw/scripts/validate-transition.py",
          "    if state.get(\"phase\", IDLE) == IDLE:\n        return named\n    gates =",
          "    return named\n    gates =")),
    ("#285 earned: a gate alone earns it",
     edit("daw/scripts/validate-transition.py",
          "    return {gate for gate in named if gates.get(gate) is True}\n",
          "    return {gate for gate in gates if gates.get(gate) is True}\n")),
    ("#285 earned: a claim from before its edge earns it",
     edit("daw/scripts/validate-transition.py",
          "    named = {gate for e in history[at + 1:] for",
          "    named = {gate for e in history for")),
    ("#285 earned: a closed ticket is asked for the gates it reset",
     edit("daw/scripts/validate-transition.py",
          "    if state.get(\"phase\", IDLE) == IDLE:\n        return named\n    gates =",
          "    gates =")),
    ("#285 earned: the refusal does not say that it can be claimed",
     edit("daw/scripts/validate-transition.py",
          "                claim = \"\" if here not in ADDED_IN or",
          "                claim = \"\" if True or")),
    ("#285 earned: the refusal offers the claim where nothing takes it",
     edit("daw/scripts/validate-transition.py",
          "                claim = \"\" if here not in ADDED_IN or",
          "                claim = \"\" if")),
    ("#285 history: history.md does not say it",
     edit("daw/scripts/validate-transition.py",
          "            lines.append(_added_line(e))\n",
          "            pass\n")),
    ("#285 history: a path writes a line of its own",
     edit("daw/scripts/validate-transition.py",
          "    return \"- %s · step added in %s · %s · %s [%s]\" % tuple(shown(str(one)) for one in (",
          "    return \"- %s · step added in %s · %s · %s [%s]\" % tuple(str(one) for one in (")),
    ("#285 history: it is not rendered again with the record",
     edit("daw/scripts/validate-transition.py",
          "        return\n    write_history(state_path)\n",
          "        return\n")),
    # #286: a changed screen owes an e2e test before VERIFY closes. One fault for each thing
    # that is a screen or a test and is not, for a level that is not set up, for which edge
    # asks, and for what `daw verify` reads (tests/test_steps_screen.py).
    ("#286 screen: any file the branch changed is one",
     edit("daw/scripts/daw_levels.py",
          "    screens = [rel for rel in changed if daw_tests.is_test_file(rel, asks)\n"
          "               and not",
          "    screens = [rel for rel in changed if not")),
    ("#286 screen: a test file `asks` matches is one",
     edit("daw/scripts/daw_levels.py",
          "\n"
          "               and not daw_tests.is_test_file(rel, tests)]\n",
          "]\n")),
    ("#286 screen: a test of the project's own command is one",
     edit("daw/scripts/daw_levels.py",
          "for glob in level[\"paths\"]] + list(\n"
          "        (data[\"tests\"].get(\"local\") or {}).get(\"paths\") or [])\n",
          "for glob in level[\"paths\"]]\n")),
    ("#286 screen: what the refusal says of them is not on one line",
     edit("daw/scripts/daw_levels.py",
          "                _few([_shown(rel) for rel in screens]),",
          "                _few(screens),")),
    ("#286 test: one the ticket added or edited does not count",
     edit("daw/scripts/daw_levels.py",
          "            if why is None:\n"
          "                return None\n"
          "            left.append(",
          "            left.append(")),
    ("#286 test: any changed file under the paths of the level is one",
     edit("daw/scripts/daw_levels.py",
          "            why = _no_test(root, rel, commits)\n",
          "            why = None\n")),
    ("#286 test: one that is skipped counts",
     edit("daw/scripts/daw_levels.py",
          "    if any(not skipped and (test is None",
          "    if any((test is None")),
    ("#286 test: a file that is not there any more counts",
     edit("daw/scripts/daw_levels.py",
          "        return \"is not there, or is no regular file\"\n",
          "        return None\n")),
    ("#286 test: a file nobody can parse counts",
     edit("daw/scripts/daw_levels.py",
          "        return \"cannot be read: %s\" % why\n",
          "        return None\n")),
    ("#286 test: a file in a language nobody reads does not count",
     edit("daw/scripts/daw_levels.py",
          "        return None if test is None or daw_tests.names_test(text, test) else \"does not name it\"\n",
          "        return \"does not name it\"\n")),
    ("#286 test: the refusal does not say why a changed file is none",
     edit("daw/scripts/daw_levels.py",
          "            left.append(\"`%s` %s\" % (_shown(rel), why))\n",
          "            pass\n")),
    ("#286 test: a link on the disk is followed",
     edit("daw/scripts/daw_levels.py",
          "    elif daw_steps._unreadable(root, rel):\n",
          "    elif False:\n")),
    ("#286 test: a link in HEAD is read",
     edit("daw/scripts/daw_levels.py",
          "    if not ask.git(root, \"ls-tree\", \"HEAD\", \"--\", \"./\" + rel).line.startswith(\"100\"):\n",
          "    if False:\n")),
    ("#286 test: one the Spec marks does not count",
     edit("daw/scripts/daw_levels.py",
          "    if any(_no_test(root, rel, commits, test) is None\n",
          "    if any(False\n")),
    ("#286 test: the mark of a test nobody wrote counts",
     edit("daw/scripts/daw_levels.py",
          "    if any(_no_test(root, rel, commits, test) is None\n",
          "    if any(_no_test(root, rel, commits) is None\n")),
    ("#286 test: the mark of another level counts",
     edit("daw/scripts/daw_levels.py",
          "                if t[\"levels\"] == [SCREENS]\n",
          "                if True\n")),
    ("#286 test: a marked one outside the paths of the level counts",
     edit("daw/scripts/daw_levels.py",
          "    return [(file, test) for file, test in out if daw_tests.is_test_file(file, paths)]\n",
          "    return out\n")),
    ("#286 test: a marked one that names no file is not looked for in its block",
     edit("daw/scripts/daw_levels.py",
          "if t[\"file\"] else listed.get(t[\"block\"], ()))]\n",
          "if t[\"file\"] else ())]\n")),
    ("#286 setup: a level with no `asks` starts git",
     edit("daw/scripts/daw_levels.py",
          "    if not asks or not paths:\n",
          "    if not paths:\n")),
    ("#286 setup: a level with no `paths` asks",
     edit("daw/scripts/daw_levels.py",
          "    if not asks or not paths:\n",
          "    if not asks:\n")),
    ("#286 setup: the levels are the checkout's and not the ticket's",
     edit("daw/scripts/daw_levels.py",
          "        data = daw_steps._recorded(root, ticket, sealed)\n"
          "    except ValueError as why:\n"
          "        return \"whether",
          "        data = daw_config.load(root)\n"
          "    except ValueError as why:\n"
          "        return \"whether")),
    ("#286 setup: a config that is not the one recorded asks for nothing",
     edit("daw/scripts/daw_levels.py",
          "        return \"whether a changed screen owes an e2e test is not known: %s\" % daw_steps.shown(\n"
          "            str(why))\n",
          "        return None\n")),
    ("#286 setup: a state that lost its `config` is not told the one it recorded",
     edit("daw/scripts/daw_levels.py",
          "    sealed = state if state.get(\"config\") is not None else dict(state, phase=\"IDLE\")\n",
          "    sealed = state\n")),
    ("#286 edge: VERIFY closes on a screen with no test",
     edit("daw/scripts/validate-transition.py",
          "        why = _daw_module(\"daw_levels\").screen_missing(root, state)\n",
          "        pass\n")),
    ("#286 edge: every edge asks it",
     edit("daw/scripts/validate-transition.py",
          "    if not why and any((e.get(\"from\"), e.get(\"to\")) == (\"VERIFY\", \"CLOSEOUT\") for e in taken):\n",
          "    if not why:\n")),
    ("#286 edge: it hides a step the ticket owes",
     edit("daw/scripts/validate-transition.py",
          "    if not why and any((e.get(\"from\"), e.get(\"to\")) == (\"VERIFY\", \"CLOSEOUT\") for e in taken):\n",
          "    if any((e.get(\"from\"), e.get(\"to\")) == (\"VERIFY\", \"CLOSEOUT\") for e in taken):\n")),
    ("#286 verify: the pull request is not asked",
     edit("daw/scripts/daw_verify.py",
          "    _check_screen(run, root, ticket, state)\n",
          "")),
    ("#286 verify: a file a build left in the checkout counts",
     edit("daw/scripts/daw_verify.py",
          "        why = daw_levels.screen_missing(root, state, commits=True)\n",
          "        why = daw_levels.screen_missing(root, state)\n")),
    ("#286 verify: a test is read from the disk of the checkout",
     edit("daw/scripts/daw_levels.py",
          "    if commits:\n"
          "        data = _at_head(root, rel)\n"
          "    elif",
          "    if")),
    ("#286 verify: git not answering is an answer",
     edit("daw/scripts/daw_verify.py",
          "        run.add(\"V9-screen\", NO_VERDICT, ticket, \"whether a changed screen has its e2e test is not \"\n"
          "                \"known (%s)\" % ask.told(exc))\n",
          "")),
    ("#286 verify: a ticket of version 1 is asked",
     edit("daw/scripts/daw_verify.py",
          "        if vt.graph_of_type(vt._run_tier(state)) != \"2\":\n",
          "        if False:\n")),
    # #294: the family map proposed from cited lines, and the forge's answers about a
    # repository and the map it holds.
    ("#294 facts: a GitHub that does not say whether it is public is private",
     edit("daw/scripts/forge.py",
          "    if public is None or (isinstance(private, bool) and private is public):\n",
          "    public = bool(public)\n    if isinstance(private, bool) and private is public:\n")),
    ("#294 facts: `visibility` and `private` that disagree are an answer",
     edit("daw/scripts/forge.py",
          "    if public is None or (isinstance(private, bool) and private is public):\n",
          "    if public is None:\n")),
    ("#294 facts: an internal repository is public",
     edit("daw/scripts/forge.py",
          "\"private\": False, \"internal\": False}",
          "\"private\": False, \"internal\": True}")),
    ("#294 facts: a GitHub that fails has no such repository",
     edit("daw/scripts/forge.py",
          "    if raw is None:\n        return _say(why, err)\n",
          "    if raw is None:\n        return None\n")),
    ("#294 facts: an Azure DevOps visibility nobody knows is private",
     edit("daw/scripts/forge.py",
          "    if public is None:\n        return _say(why, \"%s: az did not say",
          "    if public is None:\n        public = False\n    if False:\n        return _say(why, \"%s: az did not say")),
    ("#294 facts: any refusal of Azure DevOps has no such repository",
     edit("daw/scripts/ask.py",
          "AZ_NO_REPO = re.compile(r\"\\bTF(?:401019|200016)\\b\")",
          "AZ_NO_REPO = re.compile(r\"\\bTF\")")),
    ("#294 map: a commit the forge does not have has no map",
     edit("daw/scripts/forge.py",
          "    if got is NO_COMMIT:\n        return _say(why, \"%s has no commit %s\" % (slug, sha))\n",
          "    if got is NO_COMMIT:\n        got = {\"text\": None, \"sha\": sha}\n")),
    ("#294 map: the commit it is asked at is left aside",
     edit("daw/scripts/forge.py",
          "    got = file_at_default(slug, MAP_FILE, cwd, env) if sha is None \\\n",
          "    got = file_at_default(slug, MAP_FILE, cwd, env) if True \\\n")),
    ("#294 row: any line of a manifest requires what it says",
     edit("daw/scripts/family_catalog.py",
          "        if (line, row[\"name\"]) not in manifest[which]:\n            return \"line %d of %s is not one that %s\" % (line, path, what)\n        found.append(manifest[which][line, row[\"name\"]])\n",
          "        found.append(\"it\")\n")),
    ("#294 row: a key of any object of a package.json is required",
     edit("daw/scripts/family_catalog.py",
          "            if len(keys) == 2 and keys[0] in sections and value is None:\n",
          "            if len(keys) == 2 and value is None:\n")),
    ("#294 row: one name in two ecosystems is one package",
     edit("daw/scripts/family_catalog.py",
          "    if found[0] != found[1]:\n",
          "    if False:\n")),
    ("#294 row: a package whose group nobody says is the same one",
     edit("daw/scripts/family_catalog.py",
          "    if None in found:\n",
          "    if False:\n")),
    ("#294 row: a repository's name is a use",
     edit("daw/scripts/family_catalog.py",
          "    if any(_names_a_repository(row[\"name\"], row[repo]) for repo in (\"repo\", \"needs\")):\n",
          "    if False:\n")),
    ("#294 row: a part of a repository's name is a use",
     edit("daw/scripts/family_catalog.py",
          "    return plain(name) in plain(slug.rsplit(\"/\", 1)[-1]) or",
          "    return plain(name) == plain(slug.rsplit(\"/\", 1)[-1]) or")),
    ("#294 row: the line of a document is a use",
     edit("daw/scripts/family_catalog.py",
          "        if _is_document(path):\n",
          "        if False:\n")),
    ("#294 row: a package two repositories list is a use",
     edit("daw/scripts/family_catalog.py",
          "        if _lists_packages(path):\n",
          "        if False:\n")),
    ("#294 row: a comment is a use",
     edit("daw/scripts/family_catalog.py",
          "        if not _has_word(_code(path, text).split(\"\\n\")[line - 1], row[\"name\"]):\n",
          "        if False:\n")),
    ("#294 row: a document inside Python code is a use",
     edit("daw/scripts/family_catalog.py",
          "            if not alone or before.rstrip().endswith(tuple(\"(,=[{+%\\\\\")):\n                return m.group()\n",
          "            return m.group()\n")),
    ("#294 row: a longer name that holds it is the name",
     edit("daw/scripts/family_catalog.py",
          "    return bool(re.search(r\"(?<![\\w-])%s(?![\\w-])\" % re.escape(name), line))\n",
          "    return name in line\n")),
    ("#294 row: another's code kept in a repository is its own",
     edit("daw/scripts/family_catalog.py",
          "        if set(where[\"path\"].split(\"/\")[:-1]) & set(_ANOTHERS):\n",
          "        if False:\n")),
    ("#294 evidence: a key nobody knows is taken",
     edit("daw/scripts/family_catalog.py",
          "    for what, keys in ((\"does not know the key\", set(raw) - set(ROW_KEYS)),\n",
          "    for what, keys in ((\"does not know the key\", set()),\n")),
    ("#294 evidence: a key written twice takes the last one",
     edit("daw/scripts/family_catalog.py",
          "    if len(out) != len(pairs):\n",
          "    if False:\n")),
    ("#294 evidence: a cited path is not looked at",
     edit("daw/scripts/family_catalog.py",
          "    if not m or not forge._safe_path(m.group(\"path\")):\n",
          "    if not m:\n")),
    ("#294 evidence: a file nobody gives leaves its row out",
     edit("daw/scripts/family_catalog.py",
          "        if got is forge.NO_VERDICT:\n            why = []  ",
          "        if got is forge.NO_VERDICT:\n            got = forge.NO_COMMIT\n        if False:\n            why = []  ")),
    ("#294 evidence: a file is asked for at each row",
     edit("daw/scripts/family_catalog.py",
          "    if key not in seen:\n        got = forge.file_at_commit(",
          "    if True:\n        got = forge.file_at_commit(")),
    ("#294 text: what the reader refuses is printed",
     edit("daw/scripts/family_catalog.py",
          "    if errors:\n        raise SystemExit(\"the families cannot be written: %s\"\n",
          "    if errors:\n        return text\n    if errors:\n        raise SystemExit(\"the families cannot be written: %s\"\n")),
    ("#294 text: a family in two parts is not said",
     edit("daw/scripts/family_catalog.py",
          "            if len(groups) > 1:\n",
          "            if False:\n")),
    ("#294 modes: a run that could not read says it refused",
     edit("daw/scripts/family_catalog.py",
          "        return 2 if isinstance(why, _NoAnswer) else 3\n",
          "        return 3\n")),
    ("#294 modes: another mode beside it is dropped and nobody says so",
     edit("daw/scripts/family_catalog.py",
          "            if getattr(args, other):\n                ap.error(\"--propose-map goes alone",
          "            if False:\n                ap.error(\"--propose-map goes alone")),
    ("#294 modes: --write with no repository for the map goes on",
     edit("daw/scripts/family_catalog.py",
          "        if args.write and not args.map_repo:\n",
          "        if False:\n")),
    ("#294 write: a public repository takes the map",
     edit("daw/scripts/family_catalog.py",
          "    if there[\"public\"] is not False:\n",
          "    if False:\n")),
    ("#294 write: a repository nobody answers for takes the map",
     edit("daw/scripts/family_catalog.py",
          "    there = forge.map_file(slug, why=why)\n",
          "    there = forge.map_file(slug, why=why)\n    if there is forge.NO_VERDICT:\n        there = {\"status\": \"no-file\", \"text\": None, \"sha\": \"\", \"public\": False}\n")),
    ("#294 write: a repository that is not there is said to be public",
     edit("daw/scripts/family_catalog.py",
          "    if there[\"status\"] == \"no-repo\":\n",
          "    if False:\n")),
    ("#294 write: the map that is there is not looked at",
     edit("daw/scripts/family_catalog.py",
          "    if there[\"status\"] != \"no-file\":\n",
          "    if False:\n")),
    ("#294 write: a map that came while it cloned is written over",
     edit("daw/scripts/family_catalog.py",
          "    if os.path.lexists(path):\n        raise SystemExit(\"%s took",
          "    if False:\n        raise SystemExit(\"%s took")),
    ("#294 write: text that is no map is pushed",
     edit("daw/scripts/family_catalog.py",
          "    if errors or len(text.encode(\"utf-8\")) > family_file.MAX_BYTES:\n",
          "    if False:\n")),
    ("#294 write: the default branch is pushed",
     edit("daw/scripts/family_catalog.py",
          "\"HEAD:refs/heads/\" + branch)):\n",
          "\"HEAD:refs/heads/main\")):\n")),
    ("#294 write: the clone stays",
     edit("daw/scripts/family_catalog.py",
          "        return _map_pull_request(slug, branch, title, body, clone)\n    finally:\n        shutil.rmtree(folder, ignore_errors=True)\n",
          "        return _map_pull_request(slug, branch, title, body, clone)\n    finally:\n        pass\n")),
    ("#294 write: az reads the file a text names with `@`",
     edit("daw/scripts/family_catalog.py",
          "said.startswith((\"-\", \"@\"))",
          "said.startswith(\"-\")")),
    ("#294 write: Azure DevOps completes the pull request by itself",
     edit("daw/scripts/family_catalog.py",
          "\"--title\", title, \"--description\", body, \"--detect\"",
          "\"--title\", title, \"--auto-complete\", \"true\", \"--description\", body, \"--detect\"")),
    ("#294 write: a branch left with no pull request is not named",
     edit("daw/scripts/family_catalog.py",
          "                        % (str(made.failure).rstrip(\".\"), left))\n",
          "                        % (str(made.failure).rstrip(\".\"), \"\"))\n")),
    ("#294 write: a text longer than the forge takes is sent whole",
     edit("daw/scripts/family_catalog.py",
          "    if len(body) > _BODY_LIMIT[shape]:\n",
          "    if False:\n")),
]


# Is there a fast layer? Asked once: without pytest installed the runner does
# not use it, and the baseline must not refuse over the absence of something it
# was never going to use. The notice comes out once, up top, so nobody reads a
# slower run as a different run.
HAVE_PYTEST = subprocess.run([sys.executable, "-c", "import pytest"],
                             capture_output=True).returncode == 0


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_MARKS = ("✓", "✗", "–", "—")


def failure_report(stdout):
    """Each `✗` of a `verify_install.sh` run, with the lines printed under it.

    A check that fails prints its details indented beneath its mark (the fast
    layer prints pytest's FAILED/ERROR lines and its tail there). The block of
    a `✗` runs until the next mark or a line no deeper than the mark itself.
    ANSI colours are stripped; the mark line comes out stripped, its details
    keep their indentation relative to it.
    """
    report, depth = [], None
    for raw in stdout.splitlines():
        ln = _ANSI.sub("", raw)
        body = ln.lstrip()
        indent = len(ln) - len(body)
        if body.startswith(_MARKS):
            depth = None
            if body.startswith("✗"):
                report.append(body.rstrip())
                depth = indent
            continue
        if depth is None:
            continue
        if not body:
            continue
        if indent <= depth:
            depth = None
            continue
        report.append(ln[depth:].rstrip())
    return report


def baseline():
    """Does the suite pass on a copy nobody mutated?

    `ask_whole_suite` reads a non-zero exit as "the suite caught the fault", and it has
    no way to tell that verdict apart from a suite that exits non-zero for a
    reason no mutation put there: a missing tool the preflight refuses over, a
    `commit.gpgsign` this machine cannot satisfy, a half-applied edit. Any one of
    those makes every fault in the list report as caught without a single check
    having examined it, and the run prints 100%.

    That is the same fabricated measurement `check_anchors` exists to prevent,
    one layer down, and it costs one run of the suite to refuse: ask the
    unmutated tree first, and say which it was.
    """
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "daw")
        shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        # NOT stopped at the first failure, and that is the difference between
        # the two questions. This one has to be able to say "the suite passes",
        # which is a statement about every check — and the run that answers it
        # yes costs the same either way, because a passing run never reaches the
        # branch that stops.
        r = subprocess.run(["bash", os.path.join(repo, "scripts", "verify_install.sh")],
                           capture_output=True, text=True, cwd=repo)
        if r.returncode != 0:
            print("The suite does not pass on an UNMUTATED copy of this tree, so every fault "
                  "below would\nbe recorded as caught without being examined. Nothing was "
                  "injected. The suite said:\n")
            # Each ✗ FIRST, with the lines printed under it, and then the tail. The
            # baseline does not stop at the first failure — it has to be able to
            # say "the suite passes", which is a statement about every check — so
            # what failed can sit four hundred lines from the end, and the tail
            # alone says "something failed" without saying what. The bare ✗ line
            # was not enough either: it names the check, and the check's own words
            # (pytest's FAILED line, for the fast layer) are what say WHICH test.
            report = failure_report(r.stdout)
            for ln in report:
                print("  " + ln)
            if report:
                print()
            out = _ANSI.sub("", r.stdout + r.stderr)
            tail = [ln for ln in out.splitlines() if ln.strip()][-25:]
            for ln in tail:
                print("  " + ln)
            return 1
        # After the suite, and not before it (#173): a suite that is already red
        # is refused from its first lines, and the fast layer, asked first, made
        # that refusal pay a whole run of `tests/` (four minutes on Linux, in the
        # suite's own guard that drives it). A green suite pays both either way.
        # The fast layer is asked here too, because `ask_whole_suite` takes a kill from
        # it: red on an unmutated copy and every fault reports as caught without
        # being examined — the fabricated hundred percent, one layer further down
        # than the one this function was written for.
        #
        # …but only when there IS one. Without pytest installed the runner never
        # asks it, so a baseline that refuses over its absence refuses a run that
        # was never going to use it. Measured in CI, which installs pyyaml and
        # not pytest: twenty-four shards refused to inject anything.
        fast = (subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q"],
                               capture_output=True, text=True, cwd=repo)
                if HAVE_PYTEST else None)
        if fast is not None and fast.returncode != 0:
            print("`tests/` does not pass on an UNMUTATED copy of this tree, and the runner "
                  "takes a kill\nfrom it. Nothing was injected. pytest said:\n")
            for ln in [l for l in fast.stdout.splitlines() if l.startswith(("FAILED ", "ERROR "))]:
                print("  " + ln)
            for ln in [l for l in (fast.stdout + fast.stderr).splitlines() if l.strip()][-15:]:
                print("  " + ln)
            return 1
        return 0


def _copy_tree(tmp):
    repo = os.path.join(tmp, "daw")
    shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    return repo


class NoAnswer(Exception):
    """What was asked about a fault was still running at its limit."""


def _answer(argv, repo, env, what):
    """ARGV run in REPO, for at most ANSWER_LIMIT_MINUTES. Past it, everything it
    started is stopped and it is `NoAnswer`, never a red: a kill is a check that
    looked and said no. Without the limit, one that hangs takes its whole shard
    with it, cancelled, and no fault of it has an answer."""
    with subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, cwd=repo, env=env,
                          start_new_session=True) as p:
        try:
            out, err = p.communicate(timeout=ANSWER_LIMIT_MINUTES * 60)
        except BaseException as exc:
            # Its whole group: killing the shell alone leaves what it started running.
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(exc, subprocess.TimeoutExpired):
                raise NoAnswer("%s did not answer in %g minutes, and was stopped"
                               % (what, ANSWER_LIMIT_MINUTES)) from None
            raise
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def _pytest(repo, args):
    """pytest in REPO. A relative PYTHONPATH, where pytest itself may be
    installed, is made absolute first, or from there it points nowhere."""
    env = dict(os.environ)
    if env.get("PYTHONPATH"):
        env["PYTHONPATH"] = os.pathsep.join(os.path.abspath(p) if p else p
                                            for p in env["PYTHONPATH"].split(os.pathsep))
    asked = [a for a in args if not a.startswith("-")]
    what = "pytest " + asked[0] + (" and %d more" % (len(asked) - 1) if asked[1:] else "")
    return _answer([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
                   repo, env, what)


def _suite(repo, *args, stop=False):
    """`verify_install.sh ARGS` in REPO, up to its first `✗` when STOP."""
    env = {k: v for k, v in os.environ.items() if k != "DAW_STOP_ON_FIRST_FAILURE"}
    if stop:
        env["DAW_STOP_ON_FIRST_FAILURE"] = "1"
    return _answer(["bash", os.path.join(repo, "scripts", "verify_install.sh"), *args],
                   repo, env, " ".join(("verify_install.sh",) + args))


def _suite_text():
    with open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8") as fh:
        return fh.read()


def ask(repo, asked):
    """(the catchers of ASKED that go red in REPO, the ones that stay green, and the
    `NoAnswer` of the one that hung, or None).

    Only they run: a test alone, or the unit of a check alone (#233). A test is
    red when pytest exits with anything but 0, or 5, which is "no test ran". A
    check is red when its own `✗` is printed and never because its unit exited
    non-zero: another check of the unit going red is not the one the line names,
    so the unit does not stop at its first `✗` either.

    The first that hangs is the last one asked: each could take the whole limit, and
    several would take the shard with them.
    """
    lines, red, green, printed = _sibling("catchers"), [], [], {}
    for c in asked:
        try:
            if c.kind == "test":
                hit = _pytest(repo, ["--", c.what]).returncode not in (0, 5)
            else:
                if c.unit not in printed:
                    printed[c.unit] = lines.reds(_suite(repo, "--unit", c.unit).stdout)
                hit = any(lines.says(c.what, r, c.unit, _suite_text()) for r in printed[c.unit])
        except NoAnswer as exc:
            return red, green, exc
        (red if hit else green).append(c)
    return red, green, None


def catchers_baseline(asked):
    """What stops each catcher of ASKED from being believed: it is red, or did not
    run, on a copy with no fault. [(catcher, why)], empty when all are green (#233).

    A catcher that is already red would count every fault it is asked about as
    caught without having looked at one.
    """
    refused = []
    with tempfile.TemporaryDirectory() as tmp:
        repo = _copy_tree(tmp)
        tests = list(dict.fromkeys(c for c in asked if c.kind == "test"))
        try:
            refused += _tests_not_green(repo, tests) if tests else []
        except NoAnswer as exc:
            refused += [(c, "with no fault injected, %s" % exc) for c in tests]
        for unit in dict.fromkeys(c.unit for c in asked if c.kind == "check"):
            try:
                r = _suite(repo, "--unit", unit)
            except NoAnswer as exc:
                refused += [(c, "with no fault injected, %s" % exc)
                            for c in dict.fromkeys(c for c in asked if c.unit == unit)]
                continue
            if r.returncode != 0:
                said = failure_report(r.stdout) or (r.stdout + r.stderr).splitlines()[-4:]
                for c in dict.fromkeys(c for c in asked if c.unit == unit):
                    refused.append((c, "unit %s is red with no fault injected: %s"
                                    % (unit, " | ".join(ln.strip() for ln in said[:6]))))
    return refused


def _tests_not_green(repo, tests):
    """The part of `catchers_baseline` about TESTS, all in one run of pytest."""
    refused = []
    r = _pytest(repo, ["-rA", "--", *[c.what for c in tests]])
    said = [ln.split(" ", 1) for ln in r.stdout.splitlines()
            if ln.startswith(("PASSED ", "FAILED ", "ERROR "))]

    def about(c, words):
        return [ln for word, ln in said if word in words
                and (ln.split(" - ")[0] == c.what or ln.startswith(c.what + "["))]
    blamed = [c for c in tests
              if about(c, ("FAILED", "ERROR")) or not about(c, ("PASSED",))]
    if r.returncode != 0 and len(tests) > 1:
        # One id pytest does not know stops all of them: ask each alone.
        blamed = [c for c in tests if _alone_is_not_green(repo, c)]
    elif r.returncode != 0:
        blamed = tests
    for c in blamed:
        one = _pytest(repo, ["-rfEs", "--", c.what])
        tail = [ln for ln in (one.stdout + one.stderr).splitlines() if ln.strip()][-4:]
        refused.append((c, "it does not pass with no fault injected: " + " | ".join(tail)))
    return refused


def _alone_is_not_green(repo, c):
    r = _pytest(repo, ["--", c.what])
    return r.returncode != 0 or not re.search(r"\b[1-9][0-9]* passed\b", r.stdout)


def ask_whole_suite(repo):
    """(whether the whole suite goes red in REPO, the catcher that says it, or None).

    `tests/` first, and it is not a shortcut: the suite RUNS pytest and refuses
    to go green with a single failure in it, so a fault that reddens pytest is one
    the suite would catch. Only a KILL is taken from there: pytest passing falls
    through to the suite. That run stops at the first `✗`: the question is "did it
    go red", most faults die early in a pass, and the variable that stops it is
    read from `bad` and nowhere else, so it can never change a verdict.
    """
    if HAVE_PYTEST:
        fast = _pytest(repo, ["-x", "-rfE", "tests/"])
        if fast.returncode != 0:
            return True, _first_test(repo, fast.stdout)
    r = _suite(repo, stop=True)
    if r.returncode == 0:
        return False, None
    return True, _first_check(r.stdout)


def _first_test(repo, stdout):
    """The catcher for the first test pytest named: a file that does not even
    import names no test, so its first one is asked."""
    for test, _line in pytest_failures(stdout):
        if "::" not in test:
            path = os.path.join(repo, test)
            m = os.path.isfile(path) and re.search(r"^def (test_\w+)", open(path, encoding="utf-8").read(),
                                                   re.M)
            if not m:
                return None
            test = "%s::%s" % (test, m.group(1))
        return _sibling("catchers").Catcher("test", test, None)
    return None


def _first_check(stdout):
    """The catcher for the first `✗` the suite printed, with the unit it was in."""
    lines, suite = _sibling("catchers"), _suite_text()
    m = re.search(r"Stopped at the first failure .*?, in unit ([a-z0-9-]+),", stdout)
    red = lines.reds(stdout)[:1]
    if not m or not red:
        return None
    unit = m.group(1)
    if unit == "none":
        # The suite's own account of a unit: it is settled after the unit closed.
        said = re.match(r"(?:unit |a unit this run owes never ran: )([a-z0-9-]+) ", red[0][0])
        unit = said.group(1) if said else unit
    text = lines.text_for(red[0], unit, suite)
    return None if text is None or unit == "none" else lines.Catcher("check", text, unit)


# What `judge` found. `caught` is None when `problem` says why there is no answer;
# `stale`, the catchers that stayed green beside a red one; `whole`, whether the
# whole suite was asked; `found`, the catcher to write when it caught the fault;
# `hung`, what a catcher that hung after a red one says of itself.
Verdict = collections.namedtuple("Verdict", "caught problem stale whole found hung", defaults=(None,))


def judge(mutate, asked, whole_suite_is_green):
    """Is the fault MUTATE caught? Its catchers ASKED are run first, alone (#233).

    One red is a kill, whatever hangs after it. With none red, one that hangs leaves
    the fault with no answer; and when all are green, or there is none, the whole suite answers,
    and only once `whole_suite_is_green()` says it passes with no fault: a suite
    that is already red would count as a kill nothing earned. The catcher it finds
    is run alone in the same copy before it is proposed, so a line that would not
    work is never printed.
    """
    with tempfile.TemporaryDirectory() as tmp:
        repo = _copy_tree(tmp)
        problem = mutate(repo)
        if problem:
            return Verdict(None, problem, [], False, None)
        red, green, hung = ask(repo, asked)
        if red:
            return Verdict(True, None, green, False, None, hung)
        if hung:
            raise hung
        if not whole_suite_is_green():
            return Verdict(None, "the whole suite is red with no fault injected, so its answer "
                                 "about this one says nothing", green, True, None)
        caught, found = ask_whole_suite(repo)
        if found is not None and not ask(repo, [found])[0]:
            found = None
        return Verdict(caught, None, green, True, found)


def flake_check(rounds, jobs):
    """The instrument's noise, measured before believing it.

    A spurious red does not get lost: it turns into a KILL. `ask_whole_suite` reads a
    non-zero exit as "the suite caught the fault", and has no way to tell it
    apart from "the suite failed on its own". Under the concurrency of a full
    run that fabricates coverage, which is the same defect `baseline` and
    `--check-anchors` exist to prevent, one layer further down.

    So the suite is run UNMUTATED, as many times as asked and at the same
    concurrency as the real run, and every check that fails is named. A check
    that fails here cannot kill anything: whatever it reports about a fault is
    about itself.

    Observed twice and not reproduced in forty targeted runs. This does not
    explain it — it makes it visible, which is what can be promised.
    """
    print(f"Midiendo el ruido: {rounds} corridas de la suite sin mutar, {jobs} a la vez.\n")

    def once(n):
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "daw")
            shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            r = subprocess.run(["bash", os.path.join(repo, "scripts", "verify_install.sh")],
                               capture_output=True, text=True, cwd=repo)
            # The ✗ as a MARKER, not anywhere in the line: there is a check
            # whose own message carries a ✗ ("…can stop the suite at the first
            # ✗…"), and searching for it at any position reported that green
            # check as noise in 24 of 24 runs. The very defect this mode exists
            # to measure, committed by the mode.
            # `failure_report` keeps each ✗ with the lines under it, so the
            # summary can say WHICH test as well as which check (#139).
            bad_lines, details, current = [], {}, None
            for ln in failure_report(r.stdout):
                if ln.startswith("✗"):
                    current = ln.lstrip("✗").strip()
                    bad_lines.append(current)
                    details[current] = []
                elif current is not None:
                    details[current].append(ln.strip())
            # Kept, not discarded: the check's name says WHICH one failed and
            # not why, and the tree is deleted on leaving the `with`. Without
            # this, every red has to be hunted down again.
            if r.returncode != 0:
                keep = os.path.join(tempfile.gettempdir(), "daw-flake-%d.log" % n)
                with open(keep, "w", encoding="utf-8") as fh:
                    fh.write(r.stdout + "\n----- stderr -----\n" + r.stderr)
            return n, r.returncode, bad_lines, details

    seen, said = {}, {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for fut in concurrent.futures.as_completed([pool.submit(once, n)
                                                    for n in range(1, rounds + 1)]):
            n, rc, bad_lines, details = fut.result()
            mark = "\033[32m✓\033[0m" if rc == 0 else "\033[31m✗\033[0m"
            print(f"  {mark} corrida {n}", file=sys.stderr, flush=True)
            for ln in bad_lines:
                seen.setdefault(ln, []).append(n)
                said.setdefault(ln, [d for d in details.get(ln, [])
                                     if d.startswith(("FAILED ", "ERROR "))])

    print(f"\n{'─' * 60}")
    if not seen:
        print(f"{rounds}/{rounds} green runs. No check failed on its own at this "
              f"concurrency — which does not prove it cannot, only that it did not here.")
        return 0
    print(f"{len(seen)} check(s) failed on an UNMUTATED tree. Whatever they report about a "
          f"fault is about themselves:")
    for ln, rounds_hit in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        print(f"  · {len(rounds_hit)}/{rounds}  {ln[:96]}")
        for d in said.get(ln, [])[:5]:
            print(f"        {d[:160]}")
    print(f"\nThe full output of every red run was kept at "
          f"{os.path.join(tempfile.gettempdir(), 'daw-flake-<n>.log')}")
    return 1


def pytest_failures(output):
    """`(test id, line)` for each FAILED/ERROR line of a `pytest -q -rfE` run."""
    named = []
    for ln in output.splitlines():
        if ln.startswith(("FAILED ", "ERROR ")):
            named.append((ln.split(" ", 1)[1].split(" - ", 1)[0].strip(), ln.strip()))
    return named


def flake_check_fast(rounds, jobs):
    """`tests/` alone, N times, under the load of a mutation shard (#139).

    The fast layer failed now and then on an unchanged tree, inside a shard,
    where several copies of the whole suite run at once, and passed minutes
    later on the same tree. So it is measured where it failed: `jobs` workers
    run `pytest tests/` on fresh unmutated copies, `rounds` times in all, while
    one unmutated `verify_install.sh` per worker keeps the machine as busy as a
    shard does. Every red run is named by its tests, and one red run in N is
    enough to exit non-zero: a test that fails one time in fifty is the defect
    this exists to find, never noise to round away.
    """
    print(f"Measuring the fast layer: {rounds} runs of tests/ on an unmutated tree, "
          f"{jobs} at a time, with {jobs} unmutated suite(s) running alongside.\n")
    done = threading.Event()

    def load():
        while not done.is_set():
            with tempfile.TemporaryDirectory() as tmp:
                repo = os.path.join(tmp, "daw")
                shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "__pycache__"))
                p = subprocess.Popen(["bash", os.path.join(repo, "scripts", "verify_install.sh")],
                                     cwd=repo, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
                while p.poll() is None:
                    if done.wait(1):
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except OSError:
                            pass
                        p.wait()
            done.wait(0.5)

    def once(n):
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "daw")
            shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            r = subprocess.run([sys.executable, "-m", "pytest", "tests/", "-q", "-rfE",
                                "-p", "no:cacheprovider"],
                               capture_output=True, text=True, cwd=repo,
                               stdin=subprocess.DEVNULL)
            out = r.stdout + r.stderr
            if r.returncode != 0:
                keep = os.path.join(tempfile.gettempdir(), "daw-flake-fast-%d.log" % n)
                with open(keep, "w", encoding="utf-8") as fh:
                    fh.write(out)
            named = pytest_failures(r.stdout)
            if r.returncode != 0 and not named:
                tail = [ln for ln in out.splitlines() if ln.strip()][-1:] or [""]
                named = [("tests/ (exit %d, no test named)" % r.returncode, tail[0].strip())]
            return n, r.returncode, named

    loaders = [threading.Thread(target=load, daemon=True) for _ in range(jobs)]
    for t in loaders:
        t.start()
    seen, said, green = {}, {}, 0
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            for fut in concurrent.futures.as_completed([pool.submit(once, n)
                                                        for n in range(1, rounds + 1)]):
                n, rc, named = fut.result()
                green += rc == 0
                mark = "\033[32m✓\033[0m" if rc == 0 else "\033[31m✗\033[0m"
                print(f"  {mark} run {n}", file=sys.stderr, flush=True)
                for test, line in named:
                    seen.setdefault(test, []).append(n)
                    said.setdefault(test, line)
    finally:
        done.set()
        for t in loaders:
            t.join()

    print(f"\n{'─' * 60}")
    print(f"{green}/{rounds} green runs of tests/ under the load of {jobs} unmutated suite(s).")
    if not seen and green == rounds:
        return 0
    print(f"{len(seen)} test(s) failed on an UNMUTATED tree:")
    for test, runs in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        print(f"  · {len(runs)}/{rounds}  {test}")
        print(f"        {said[test][:200]}")
    print(f"\nThe full output of every red run was kept at "
          f"{os.path.join(tempfile.gettempdir(), 'daw-flake-fast-<n>.log')}")
    return 1


# ── What a fault costs, and the shards that follow from it (#130, #233) ──────
#
# The count used to be edited by hand in a workflow, the one file the autopilot
# cannot push, by every pull request that added enough faults (#130). Then it was
# minutes a fault, the same for all of them, and a fault paid for the whole suite
# even when one check was known to catch it. Each fault now costs what its
# catchers cost, read from `scripts/suite_costs.txt`: a check, its unit; a test,
# its file; a fault with no line, the whole suite.
#
# The mutations job's `timeout-minutes` in mutations.yml; a test keeps them equal.
JOB_LIMIT_MINUTES = 180
# What a shard should take, and what it may take when that needs more than
# GitHub's jobs, or one fault does not fit: two thirds of the limit. The estimate
# is a mean, and runners spread wide around it (#181, #227).
SHARD_TARGETS = (30, JOB_LIMIT_MINUTES * 2 // 3)
# How long one question about a fault may take before it has no answer. The dearest
# one, the whole suite, takes about 15 minutes there and shares the machine with
# another; and one that hangs at the end of the longest shard still fits the limit.
ANSWER_LIMIT_MINUTES = 40
# The default `--jobs` on GitHub's runners: how many faults a shard injects at once.
RUNNER_JOBS = 2
# `suite_costs.txt` holds minutes of macOS, and the shards run on Linux: the test files that
# took 51.8 there took about 13.3 here (#275).
MACOS_TO_LINUX = 4
# What a fault costs beside its catchers: the copy of the tree and the fixtures
# a unit builds before its first check.
FAULT_MINUTES = 0.1
# GitHub refuses to start a matrix of more than 256 jobs. A plan past it fails
# red with the reason, instead of a workflow that never starts.
MAX_SHARDS = 256


class Costs:
    """What each thing a shard runs costs, in thousandths of a minute, as ints: a
    sum of floats differs between Python versions, and two jobs that do not agree
    on the plan run a list nobody planned (#173)."""

    def __init__(self):
        self.shards = _sibling("suite_shards")
        self.costs = self.shards.read_costs(self.shards.SUITE)
        self.notes, self.known = [], {}
        table = self.shards.units(self.shards.SUITE)
        self.parts = self.shards.part_items(table, self.shards.SUITE)
        tests = sum(self.in_a_sum("test", f) for f in self.shards.test_files(self.shards.SUITE))
        self.whole = sum(self.in_the_whole(u) for u, _ in table)
        # `baseline()` runs the whole suite, then `tests/` again on its own.
        self.whole_baseline = self.whole + tests
        self.setup = self.shards.milli(self.shards.PREFLIGHT_MINUTES)
        self.fault = self.shards.milli(FAULT_MINUTES)

    def of(self, key):
        """What KEY, ("test", file) or ("unit", id), costs once. One with no
        measured cost takes the largest of its kind, as the suite's own plan does."""
        if key not in self.known:
            kind, name = key
            if name in self.parts:
                inner = "guard" if name.startswith("guards-") else "test"
                self.known[key] = sum(self.of((inner, item)) for item in self.parts[name])
            else:
                macos = self.shards.item_cost(kind, name, self.costs, self.notes)
                self.known[key] = -(-macos // MACOS_TO_LINUX)
        return self.known[key]

    def in_a_sum(self, kind, name):
        """What an item costs as one of many: measured, or the mean of its kind.
        The largest is right for one catcher alone, and added once per test file
        nobody has measured it made the whole suite, which each fault with no
        line pays for, too dear for the matrix (#275)."""
        known = self.costs[kind].values()
        if name in self.costs[kind] or not known:
            return self.of((kind, name))
        return -(-sum(known) // (len(known) * MACOS_TO_LINUX))

    def in_the_whole(self, unit):
        """What a unit costs in a run of the whole suite."""
        if unit not in self.parts:
            return self.in_a_sum("unit", unit)
        inner = "guard" if unit.startswith("guards-") else "test"
        return sum(self.in_a_sum(inner, item) for item in self.parts[unit])


def _keys(asked):
    """What the catchers ASKED run: a test's file, once per test, and each unit once."""
    return ([("test", c.what.split("::")[0]) for c in asked if c.kind == "test"]
            + sorted({("unit", c.unit) for c in asked if c.kind == "check"}))


class Shard:
    """One shard as it fills up: its faults, and about how long it takes."""

    def __init__(self, costs):
        self.costs, self.faults, self.baselines = costs, [], set()
        self.load, self.workers = costs.setup, [0] * RUNNER_JOBS

    def with_fault(self, asked):
        """(estimate, its baselines' load, its workers, its baselines) with one fault more."""
        keys = _keys(asked) or [None]
        new = set(keys) - self.baselines
        load = self.load + sum(self.costs.whole_baseline if k is None else self.costs.of(k)
                               for k in new)
        cost = self.costs.fault + sum(self.costs.whole if k is None else self.costs.of(k)
                                      for k in keys)
        workers = sorted(self.workers)
        workers[0] += cost
        return load + max(workers), load, workers, self.baselines | new

    def add(self, fault, asked):
        _, self.load, self.workers, self.baselines = self.with_fault(asked)
        self.faults.append(fault)

    def minutes(self):
        return (self.load + max(self.workers)) / 1000


def _pack(faults, lines_of, costs, target):
    """FAULTS, in their order, into shards of at most TARGET minutes; None when one
    does not fit alone."""
    shards = []
    for f in faults:
        asked = lines_of(f)
        if not shards or shards[-1].with_fault(asked)[0] > target * 1000:
            shards.append(Shard(costs))
            if shards[-1].with_fault(asked)[0] > target * 1000:
                return None
        shards[-1].add(f, asked)
    return shards


def shard_plan(faults, lines):
    """The shards that inject FAULTS, numbers of the list, given the catchers LINES.

    Faults with the same catchers sit together, so each shard pays few
    baselines, and the faults with no line get shards of their own, so only those
    pay the whole suite's. As few shards as hold the list at the first target;
    past `MAX_SHARDS`, or with a fault that does not fit it, at the second. No
    fault at all is one empty shard, because GitHub refuses an empty matrix.
    """
    costs = Costs()

    def lines_of(f):
        return lines.get(MUTATIONS[f - 1][0], [])
    if not faults:
        return [Shard(costs)]
    known = sorted((f for f in faults if lines_of(f)), key=lambda f: (_keys(lines_of(f)), f))
    unknown = sorted(f for f in faults if not lines_of(f))
    for target in SHARD_TARGETS:
        groups = [_pack(group, lines_of, costs, target) for group in (known, unknown)]
        if None in groups:
            continue
        shards = groups[0] + groups[1]
        if len(shards) <= MAX_SHARDS:
            return shards
    raise SystemExit("%d faults do not fit %d shards of %d minutes, and GitHub starts at most %d "
                     "jobs in a matrix. %d of them have no line in scripts/catchers.d/, and each "
                     "of those costs the whole suite, about %.0f minutes: `mutate.py "
                     "--write-catchers` writes them." % (
                         len(faults), MAX_SHARDS, SHARD_TARGETS[-1], MAX_SHARDS, len(unknown),
                         costs.whole / 1000))


def plan_shards(faults, lines):
    """`--plan-shards`: the plan, in the `name=value` lines `$GITHUB_OUTPUT` reads."""
    shards = shard_plan(faults, lines)
    n = len(shards)
    print("mutations-shards=%s" % json.dumps(list(range(1, n + 1)), separators=(",", ":")))
    print("mutations-count=%d" % n)
    # stderr: stdout is `$GITHUB_OUTPUT`.
    print("%d fault(s), %d with no line, in %d shard(s); the longest takes about %.0f of its %d "
          "minutes." % (len(faults), sum(1 for f in faults if not lines.get(MUTATIONS[f - 1][0])),
                        n, max(s.minutes() for s in shards), JOB_LIMIT_MINUTES), file=sys.stderr)
    return 0


def shard_faults(spec, faults, lines):
    """The faults `--shard I/N` injects, of the FAULTS selected."""
    try:
        i, n = (int(x) for x in spec.split("/"))
    except ValueError:
        raise SystemExit(f"--shard {spec}: expected I/N, as in 3/10")
    if not 1 <= i <= n:
        raise SystemExit(f"--shard {spec}: I has to be between 1 and N")
    shards = shard_plan(faults, lines)
    if n != len(shards):
        raise SystemExit("--shard %s: the plan for these faults has %d shard(s) (--plan-shards), so "
                         "slicing them in %d would leave some out" % (spec, len(shards), n))
    return sorted(shards[i - 1].faults)


# ── What a change can alter (#233) ───────────────────────────────────────────

# What decides whether a fault counts as caught. With everything they reach, and
# `catchers.py`, this is "how a fault is judged": change it and every answer may.
JUDGES = ("judge", "ask", "ask_whole_suite", "catchers_baseline", "baseline",
          "edit", "edit_re", "multi", "delete", "json_edit", "copy_to")


def _git(*argv):
    r = subprocess.run(["git", *argv], capture_output=True, text=True, cwd=ROOT)
    return r.stdout if r.returncode == 0 else None


def base_commit(ref=None):
    """The commit a change is compared with: the merge base with REF. With no REF,
    with the pull request's base branch in CI, or `origin/main`; None when
    neither is there (a copy with no git, which is what every fault runs in)."""
    top = _git("rev-parse", "--show-toplevel")
    here = top is not None and os.path.realpath(top.strip()) == os.path.realpath(ROOT)
    given = [ref] if ref else ["origin/" + b for b in (os.environ.get("GITHUB_BASE_REF"), "main") if b]
    for candidate in given if here else []:
        commit = _git("rev-parse", "--verify", "--quiet", "--end-of-options", candidate + "^{commit}")
        base = commit and _git("merge-base", commit.strip(), "HEAD")
        if base:
            return base.strip()
    if ref:
        raise SystemExit("--base %s: git finds no such commit, or none in common with HEAD. Fetch "
                         "the base branch first: a shallow clone has no merge base." % ref)
    return None


def _names(text):
    """{name: its syntax tree} of what a module defines at its top level, with no
    comment, no docstring and no line number in it."""
    out = {}
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Module)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) \
                and isinstance(node.body[0].value.value, str):
            node.body = node.body[1:]
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                for name in ast.walk(target):
                    if isinstance(name, ast.Name):
                        out[name.id] = node
    return out


def _reach(node, names, stop=()):
    """{name: dump} of the module's own names that NODE uses, and that those use."""
    out, todo = {}, [node]
    while todo:
        for part in ast.walk(todo.pop()):
            if isinstance(part, ast.Name) and part.id in names and part.id not in out \
                    and part.id != "MUTATIONS" and part.id not in stop:
                out[part.id] = ast.dump(names[part.id])
                todo.append(names[part.id])
    return out


def listed(text):
    """{description: what the entry says} of the list in TEXT, a `mutate.py`. Read,
    never run: the base's is somebody else's code by the time this one runs. What
    an entry says is its syntax tree and the helpers it names (`_drop_gate`…)."""
    names = _names(text)
    entries = getattr(getattr(names.get("MUTATIONS"), "value", None), "elts", [])
    return {ast.literal_eval(e.elts[0]): (ast.dump(e), sorted(_reach(e, names, JUDGES).items()))
            for e in entries}


def judging(text, catchers_text):
    """What decides whether a fault is caught, in TEXT, a `mutate.py`, and its `catchers.py`."""
    names = _names(text)
    out = {}
    for judge_ in JUDGES:
        if judge_ in names:
            out[judge_] = ast.dump(names[judge_])
            out.update(_reach(names[judge_], names))
    return out, sorted((n, ast.dump(t)) for n, t in _names(catchers_text or "").items())


def _written_lines(texts):
    """{fault: the lines that name it}, of the texts of `catchers.d/`, as they are written."""
    out = {}
    for text in texts:
        for raw in text.splitlines():
            if _sibling("catchers").is_line(raw):
                out.setdefault(raw.split("\t")[0], set()).add(raw)
    return out


def _read(rel):
    try:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def _files_of(mutate):
    """The files a fault breaks, every piece's; None when a piece does not say."""
    probes = getattr(mutate, "probes", None) or [getattr(mutate, "probe", None)]
    return None if None in probes else {p[1] for p in probes}


def select(base, lines):
    """The faults whose answer the change since the commit BASE can alter.

    A pull request asks a narrower question than the weekly run: not "can the
    suite fail anywhere" but "can it still fail where this change went". Running
    the whole list on every push made the honest measurement so expensive that
    the temptation is always to delete faults from it. So the list stays whole,
    and the pull request runs the part of it that can say anything about it: the
    faults it adds or changes, those whose line it changes, those whose file it
    touches, and those whose catcher's test file or unit it touches. A fault with
    no line is not picked by a touched test or unit, because nothing says what
    catches it.

    Everything, when how a fault is judged changed: each answer may have.
    """
    everything = set(range(1, len(MUTATIONS) + 1))
    catchers = _sibling("catchers")
    now, then = _read("scripts/mutate.py"), _git("show", base + ":scripts/mutate.py") or ""
    if judging(now, _read("scripts/catchers.py")) != \
            judging(then, _git("show", base + ":scripts/catchers.py")):
        return everything
    diff = _git("diff", "--name-only", "--no-renames", "-z", base, "HEAD")
    if diff is None:
        raise SystemExit("--select: git could not say which files changed since %s." % base)
    touched = set(diff.split("\0")) - {""}
    names_now, names_then = _names(now), _names(then)
    names_now.pop("MUTATIONS", None), names_then.pop("MUTATIONS", None)
    if {n: ast.dump(t) for n, t in names_now.items()} == {n: ast.dump(t) for n, t in names_then.items()}:
        # Adding to the list is not touching the runner the list also breaks.
        touched.discard("scripts/mutate.py")
    entries_now, entries_then = listed(now), listed(then)
    units_now = catchers.unit_texts(_suite_text())
    units_then = catchers.unit_texts(_git("show", base + ":scripts/verify_install.sh") or "")
    # The code outside every unit is every unit's.
    moved = {u for u in units_now if units_now[u] != units_then.get(u)}
    # A part of tests/ is one of them with no boundary of its own to read (#275).
    moved = set(units_now) | _pinned_units() if None in moved else moved
    folder = "scripts/%s/" % catchers.DIR_NAME
    listing = (_git("ls-tree", "-z", "--name-only", base, folder) or "").split("\0")
    written_then = _written_lines(_git("show", "%s:%s" % (base, p)) or "" for p in listing if p)
    here = os.path.join(ROOT, folder)
    written_now = _written_lines(_read(folder + n) for n in
                                 (sorted(os.listdir(here)) if os.path.isdir(here) else []))
    out = set()
    for i, (label, mutate) in enumerate(MUTATIONS, 1):
        files = _files_of(mutate)
        if (entries_now.get(label) != entries_then.get(label)
                or written_now.get(label) != written_then.get(label)
                or files is None or files & touched
                or any(t.startswith(f + "/") for f in files for t in touched)
                or any(k[1] in (touched if k[0] == "test" else moved)
                       for k in _keys(lines.get(label, [])))):
            out.add(i)
    return out


def _agree(n, same):
    """The longest length up to N that SAME says yes to, found by halves."""
    low = 0
    while low < n:
        half = (low + n + 1) // 2
        low, n = (half, n) if same(half) else (low, half - 1)
    return low


def _syntax_problem(rel, text, mutated, cache):
    """What stops MUTATED, the file REL whose text is TEXT once broken, from parsing.

    Only the top-level statements the change falls in are compiled, with the one
    after them: what is above is as it was, and what is below starts anew. Whole
    files, one of them this one with its list, took more than half of the check.
    """
    spans = cache.get(("statements", rel))
    if spans is None:
        lines = [0]
        for ln in text.splitlines(keepends=True):
            lines.append(lines[-1] + len(ln))
        try:
            nodes = ast.parse(text).body
        except SyntaxError:
            nodes = []
        spans = cache[("statements", rel)] = [
            (lines[min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])]) - 1],
             lines[n.end_lineno]) for n in nodes]
    short = min(len(text), len(mutated))
    head = _agree(short, lambda k: text[:k] == mutated[:k])
    tail = _agree(short - head, lambda k: text[len(text) - k:] == mutated[len(mutated) - k:])
    first = max([start for start, _ in spans if start < head] or [0])
    after = [end for start, end in spans if start >= len(text) - tail]
    last = len(mutated) - (len(text) - after[0]) if after else len(mutated)
    try:
        compile(mutated[first:last], rel, "exec")
    except SyntaxError as exc:
        return exc.msg, (exc.lineno or 1) + mutated.count("\n", 0, first)
    return None


def _probe_problem(probe, cache):
    """What stops one probe's edit from applying, or None when it applies.

    `cache` holds each file's text, read once and shared across the list.
    """
    if probe is None:
        return "carries no probe — this constructor cannot be checked cheaply"
    kind, rel, needle = probe[0], probe[1], probe[2]
    path = os.path.join(ROOT, rel)
    if not os.path.exists(path):
        return f"{rel} does not exist"
    if kind == "regex":
        if rel not in cache:
            cache[rel] = open(path, encoding="utf-8").read()
        _rx = re.compile(probe[2], re.M)
        _out, _n = _rx.subn(probe[3], cache[rel], count=probe[5] if len(probe) > 5 else 1)
        if not _n:
            return "%s is gone from %s" % (probe[4], rel)
        if _out == cache[rel]:
            return "%s: the substitution changes nothing in %s" % (probe[4], rel)
        if rel.endswith(".py"):
            _bad = _syntax_problem(rel, cache[rel], _out, cache)
            if _bad:
                return "leaves %s uncompilable (%s, line %s)" % ((rel,) + _bad)
        return None

    if kind == "text":
        if rel not in cache:
            cache[rel] = open(path, encoding="utf-8").read()
        if needle not in cache[rel]:
            return f"the anchor is gone from {rel}"
        # …and the mutated file still has to be the same LANGUAGE. A
        # "mutation" that leaves Python unparseable does not inject the
        # defect it names — every check dies on the import, the run records
        # a kill, and the fault it claimed to measure was never in the tree.
        # One of these shipped, and it read as covered for as long as it
        # existed. Compiled in memory: the answer is a parse, not a copy.
        # …except when NOT parsing IS the defect. There is a check that
        # asserts a script in `scripts/` stops parsing and nobody runs it
        # until CI; the only fault that can trigger it is one that breaks
        # the syntax. The guard exists for the accidental case, not this one.
        # Each piece of a `multi()` is parsed against the file as it is now:
        # pieces that edit the same file are not stacked here.
        if rel.endswith(".py") and not (len(probe) > 5 and probe[5]):
            text, new, last = cache[rel], probe[3], probe[4]
            if last:
                head, _, tail = text.rpartition(needle)
                mutated = head + new + tail
            else:
                mutated = text.replace(needle, new, 1)
            bad = _syntax_problem(rel, text, mutated, cache)
            if bad:
                return ("leaves %s unparseable (%s at line %s), so it measures "
                        "the file not compiling, not the defect it names" % ((rel,) + bad))
    return None


def check_anchors(base=None):
    """Does every mutation still find the thing it is supposed to break?

    A mutation whose anchor moved is not a mutation: it is a line in a list, and
    the run reports it apart from the kill rate so it cannot be read as a pass.
    But it reports it after injecting the other two hundred, which is thirty
    minutes in CI and hours in one process — for a question that is a substring
    search. Asked here, the answer arrives before the run.

    Whoever edits a file this list quotes finds out from the suite that runs in
    two minutes, instead of from the job that runs last.

    And what #233 adds: every line of `scripts/catchers.d/` says something usable,
    and a fault the change since BASE adds has one. One the base already had with
    no line is not asked for it.
    """
    base = base_commit(base)
    cache, stale = {}, []
    for i, (label, mutate) in enumerate(MUTATIONS, 1):
        # Every piece of a `multi()`, not only the first: a later piece whose
        # anchor moved is a fault that cannot be injected all the same (#202).
        # The first stale piece is reported, once per mutation.
        for probe in getattr(mutate, "probes", None) or [getattr(mutate, "probe", None)]:
            why = _probe_problem(probe, cache)
            if why:
                stale.append((i, label, why))
                break
    # Two entries that inject the SAME edit are one fault counted twice: the
    # denominator grows, the percentage moves, and nothing new was ever tried.
    # A pair shipped that way and neither run could see it — both were killed by
    # the same check, which is exactly how a duplicate hides.
    #
    # `text` probes only. The `exists` constructors legitimately collide — six
    # groups of `delete`/`json_edit` mutations name one file and change
    # different things inside it, and treating those as duplicates would report
    # correct entries as defects.
    first = {}
    for i, (label, mutate) in enumerate(MUTATIONS, 1):
        probe = getattr(mutate, "probe", None)
        if not probe or probe[0] != "text":
            continue
        if probe in first:
            stale.append((i, label, "injects exactly what mutation %d injects — one fault counted "
                                    "twice, and the kill rate is a percentage of the list"
                                    % first[probe]))
        else:
            first[probe] = i

    # A line names its fault by the description, so two faults cannot share one.
    said = {}
    for i, (label, _) in enumerate(MUTATIONS, 1):
        if label in said:
            stale.append((i, label, "has the description of mutation %d, and a line of "
                                    "scripts/catchers.d/ could not tell them apart" % said[label]))
        elif re.search(r"[\t\n]|^\s|\s$", label):
            stale.append((i, label, "a description with a tab, a line break or a space at its ends "
                                    "cannot be written in scripts/catchers.d/"))
        said.setdefault(label, i)

    if stale:
        print(f"check-anchors: {len(stale)} of {len(MUTATIONS)} mutations no longer apply.\n"
              "A mutation that cannot be injected proves nothing, and the list is the "
              "coverage figure:")
        for i, label, why in stale:
            print(f"  {i:3d}. {label}\n       {why}")
        return 1
    unnamed = check_catchers(base)
    if unnamed:
        print("check-anchors: what catches a fault has to be written with it:")
        for problem in unnamed:
            print("  " + problem)
        return 1
    print(f"check-anchors: all {len(MUTATIONS)} mutations still find what they break.")
    return 0


def cover(path, faults, lines, planned=None):
    """Do the shards in this workflow add up to every mutation, or only look it?

    A matrix entry deleted, or an N that stopped matching the list it is paired
    with, leaves faults that no job injects — and every job that did run is
    green, so the workflow reports success for a measurement it never took. This
    reads the file GitHub reads and adds the slices back up.

    The count is not the workflow's to write (#130): the matrix has to be the
    `fromJSON` of a job that runs `mutate.py --plan-shards`, and `--shard` has to
    read its N from that same job, so adding faults never means editing a
    workflow. A literal list or a literal `/N` is refused, and so is a shard that
    is not handed the plan's own selection (`--faults`): it would slice another
    list. The shards are added up with `shard_plan`, the arithmetic the plan job
    printed, over `planned` when it is given: the shard list that actually ran
    (`--shards`), which is how the coverage job checks the real run and not only
    the file.
    """
    count = len(faults)
    import yaml
    wf = yaml.safe_load(open(path, encoding="utf-8"))
    jobs = wf.get("jobs", {})
    steps = [(name, s) for name, job in jobs.items() for s in job.get("steps", [])]
    plan = shard_plan(faults, lines)
    # Every `--shard` of a step, because one step can carry several: the pull
    # request's, the merge queue's and main's branches of one `if`. They are
    # alternatives, so the step counts once, and each one is held to the same
    # rules: a literal count in the branch main runs is still a literal count.
    found = []
    for name, s in steps:
        run = str(s.get("run", ""))
        ms = list(re.finditer(r"--shard\s+(\$\{\{.*?\}\}|[^\s/]+)/(\$\{\{.*?\}\}|\S+)", run))
        if ms:
            found.append((name, ms, s))
    if not found:
        print(f"cover: no step in {path} runs a sharded mutation job — nothing to check")
        return 1

    counted, problems = {}, []
    for job_name, ms, step in found:
        job = jobs[job_name]
        # A job that does not run covers nothing, and a job whose failure is
        # swallowed measures nothing. Both were counted as full coverage: the
        # arithmetic added up while the workflow was reporting on a run that
        # either never happened or could not go red.
        cond = job.get("if")
        if cond is not None and str(cond).strip().lower() not in ("true", "${{ true }}"):
            problems.append(f"{job_name}: the job is conditional (`if: {cond}`), so its shards "
                            "may cover nothing on a given run")
            continue
        for label, obj in ((job_name, job), *((f"{job_name} step", s) for _, s in
                                              [(job_name, st) for st in job.get("steps", [])])):
            if obj.get("continue-on-error"):
                problems.append(f"{label}: continue-on-error, so a surviving mutation is green")
        spellings = sorted({m.group(0) for m in ms})
        literal = [m.group(0) for m in ms if re.fullmatch(r"\d+", m.group(2))]
        if literal:
            problems.append(f"{job_name}: `{literal[0]}` tells the shard a literal count. The count "
                            "is the plan's to compute: read it from "
                            "`needs.<plan>.outputs.<job>-count`, so adding faults never means "
                            "editing the workflow")
            continue
        if len(spellings) > 1:
            problems.append(f"{job_name}: the branches of one step shard differently "
                            f"({', '.join(spellings)}), so which faults run depends on the event")
            continue
        index, told = ms[0].group(1), ms[0].group(2)
        km = re.fullmatch(r"\$\{\{\s*matrix\.(\w+)\s*\}\}", index)
        if not km:
            problems.append(f"{job_name}: --shard {index}/… is not read from the matrix")
            continue
        key = km.group(1)
        cm = re.fullmatch(r"\$\{\{\s*needs\.([\w-]+)\.outputs\.([\w-]+)-count\s*\}\}", told)
        if not cm:
            problems.append(f"{job_name}: --shard reads its count from {told}, which is not "
                            "a plan job's `<job>-count` output")
            continue
        entries = job.get("strategy", {}).get("matrix", {}).get(key)
        if entries is None:
            problems.append(f"{job_name}: --shard reads matrix.{key}, and the matrix has no {key}")
            continue
        if isinstance(entries, list):
            problems.append(f"{job_name}: matrix.{key} is a literal list of {len(entries)} "
                            "shards. It has to be `fromJSON(needs.<plan>.outputs.<job>-shards)`, "
                            "so the count follows the list without editing the workflow")
            continue
        mm = re.fullmatch(r"\$\{\{\s*fromJSON\(\s*needs\.([\w-]+)\.outputs\.([\w-]+)-shards"
                          r"\s*\)\s*\}\}", str(entries))
        if not mm:
            problems.append(f"{job_name}: matrix.{key} is {entries}, which is not the "
                            "`fromJSON` of a plan job's `<job>-shards` output")
            continue
        if mm.groups() != cm.groups():
            problems.append(f"{job_name}: the matrix reads {mm.group(1)}'s {mm.group(2)} plan and "
                            f"--shard reads {cm.group(1)}'s {cm.group(2)} count, so the shards run "
                            "are not the shards they are told about")
            continue
        src, which = mm.groups()
        needs = job.get("needs", [])
        if src not in ([needs] if isinstance(needs, str) else needs):
            problems.append(f"{job_name}: reads needs.{src}, and the job does not need {src}")
            continue
        planner = jobs.get(src) or {}
        if not any(re.search(r"scripts/mutate\.py\s+--plan-shards\b", str(st.get("run", "")))
                   for st in planner.get("steps", [])):
            problems.append(f"{job_name}: its shards come from `{src}`, a job that does not run "
                            "`scripts/mutate.py --plan-shards`")
            continue
        outputs = planner.get("outputs") or {}
        absent = [o for o in (f"{which}-shards", f"{which}-count") if o not in outputs]
        if absent:
            problems.append(f"{job_name}: `{src}` has no output {', '.join(absent)}")
            continue
        handed = re.search(r"--faults\s+\"?\$(\w+)\"?", str(step.get("run", "")))
        env = str((step.get("env") or {}).get(handed.group(1), "")) if handed else ""
        if not re.fullmatch(r"\$\{\{\s*needs\.%s\.outputs\.faults\s*\}\}" % re.escape(src), env):
            problems.append(f"{job_name}: its shards are not handed `{src}`'s own selection "
                            f"(`--faults` with needs.{src}.outputs.faults), so they slice another list")
            continue
        n = len(plan)
        ran = list(range(1, n + 1)) if planned is None else list(planned)
        print(f"cover: {job_name} runs {len(ran)} shard(s) of {n} planned for {count} mutations: "
              f"{ran}")
        outside = sorted(i for i in ran if not 1 <= i <= n)
        if outside:
            problems.append(f"{job_name}: shards {outside} are past the {n} each one is told of")
        for i in ran:
            if 1 <= i <= n:
                for idx in plan[i - 1].faults:
                    counted[idx] = counted.get(idx, 0) + 1

    missing = sorted(set(faults) - set(counted))
    if missing:
        problems.append(f"{len(missing)} mutations are in no shard: "
                        + ", ".join(str(i) for i in missing[:12])
                        + (" …" if len(missing) > 12 else ""))
    # "Each exactly once" was printed and never measured. Two workflows sharding
    # the same list, or one job's matrix overlapping another's, doubles the cost
    # and hides that some other slice is empty.
    twice = sorted(i for i, c in counted.items() if c > 1)
    if twice:
        problems.append(f"{len(twice)} mutations are injected more than once: "
                        + ", ".join(str(i) for i in twice[:12])
                        + (" …" if len(twice) > 12 else ""))
    if problems:
        print(f"cover: the sharded run does NOT cover all {count} mutations")
        for p in problems:
            print(f"  {p}")
        return 1
    print(f"cover: the shards in {os.path.basename(path)} run all {count} mutations selected, "
          f"each exactly once.")
    return 0


def _write_command(numbers):
    return ("python3 scripts/mutate.py --write-catchers --issue <the issue's number> --only %s"
            % " ".join(str(n) for n in numbers))


def read_catchers():
    """{fault: its catchers} of `scripts/catchers.d/`, or the reason it cannot be read."""
    catchers = _sibling("catchers")
    if not os.path.isdir(os.path.join(ROOT, "scripts", catchers.DIR_NAME)):
        return {}
    try:
        return catchers.read([label for label, _ in MUTATIONS], _suite_text(), _pinned_units(), ROOT)
    except catchers.Refused as exc:
        raise SystemExit("catchers: %s" % exc)


def _pinned_units():
    shards = _sibling("suite_shards")
    return {u for u, _ in shards.units(shards.SUITE)}


def check_catchers(base):
    """The problems of the faults' lines: a line that says nothing usable, and a
    fault the change adds with none (#233). BASE is the commit it is compared with."""
    try:
        lines = read_catchers()
    except SystemExit as exc:
        return [str(exc)]
    if base is None:
        print("check-anchors: no base branch to compare with here, so whether a new fault came "
              "with its line was not asked. Give it with --base.")
        return []
    before = listed(_git("show", base + ":scripts/mutate.py") or "")
    bare = [(i, label) for i, (label, _) in enumerate(MUTATIONS, 1)
            if label not in before and not lines.get(label)]
    if not bare:
        return []
    return ["%d. %s" % fault for fault in bare] + [
        "These %d fault(s) this change adds have no line in scripts/catchers.d/. Write them with:\n  %s"
        % (len(bare), _write_command([i for i, _ in bare]))]


def write_catchers(issue, numbers, lines, jobs):
    """`--write-catchers`: find what catches each fault that has no line, and add
    the lines to `scripts/catchers.d/<ISSUE>.txt`. 1 when one was not found."""
    todo = [i for i in numbers if not lines.get(MUTATIONS[i - 1][0])]
    if not todo:
        print("Every one of these faults has its line already: nothing to write.")
        return 0
    if baseline() != 0:
        return 1
    print("Asking the whole suite what catches %d fault(s), %d at a time.\n" % (len(todo), jobs))
    verdicts, _ = inject([(i, MUTATIONS[i - 1]) for i in todo], {}, jobs, lambda: True)
    found = {i: v.found for i, v in verdicts.items() if v.found is not None}
    refused = dict(catchers_baseline(found.values())) if found else {}
    catchers = _sibling("catchers")
    good = [catchers.line_of(MUTATIONS[i - 1][0], c) for i, c in sorted(found.items())
            if c not in refused]
    if good:
        folder = os.path.join(ROOT, "scripts", catchers.DIR_NAME)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "%d.txt" % issue)
        text = _read(os.path.relpath(path, ROOT))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(("\n" if text and not text.endswith("\n") else "")
                     + "".join(ln + "\n" for ln in good))
        print("\nWrote %d line(s) to %s." % (len(good), os.path.relpath(path, ROOT)))
    left = [i for i in todo if i not in found or found[i] in refused]
    for i in left:
        v = verdicts[i]
        print("  %d. %s: %s" % (i, MUTATIONS[i - 1][0], v.problem or (
            refused[found[i]] if i in found else
            "the suite catches it, and no single check of it goes red alone" if v.caught else
            "SURVIVED: nothing in the suite catches it")))
    return 1 if left else 0


def join_catchers(folder):
    """`--join-catchers`: the lines each shard of a run left in FOLDER, as one file
    of `catchers.d/`, on stdout. They are data: read by the reader of the tree's own
    lines, and refused with it."""
    catchers = _sibling("catchers")
    labels, units, out = {label for label, _ in MUTATIONS}, _pinned_units(), []
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            try:
                out += catchers.parse(fh.read(), name, labels, _suite_text(), units, ROOT)
            except catchers.Refused as exc:
                raise SystemExit("--join-catchers: %s" % exc)
    order = {label: i for i, (label, _) in enumerate(MUTATIONS)}
    for label, catcher in sorted(dict.fromkeys(out), key=lambda lc: order[lc[0]]):
        print(catchers.line_of(label, catcher))
    return 0


def inject(chosen, lines, jobs, whole_suite_is_green):
    """({number: Verdict}, {number: seconds}) of the faults CHOSEN, `jobs` at a time.

    In parallel, and the only thing that changes is the wall clock: each fault
    gets a private copy of the tree and the suite anchors every scratch path to a
    `mktemp -d` of its own, so two faults share nothing. Threads, not processes:
    every worker waits on a child process with the GIL released, and the faults
    are closures, which do not pickle.
    """
    verdicts, took = {}, {}

    def one(i, label, mutate):
        started = time.monotonic()
        try:
            return judge(mutate, lines.get(label, []), whole_suite_is_green)
        except NoAnswer as exc:
            return Verdict(None, str(exc), [], False, None)
        except Exception as exc:                                  # noqa: BLE001
            return Verdict(None, f"the worker died: {exc.__class__.__name__}: {exc}", [], False, None)
        finally:
            took[i] = time.monotonic() - started
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(one, i, label, mutate): (i, label) for i, (label, mutate) in chosen}
        # A line per fault as it closes, to stderr, so the run says something
        # while it runs. Not to stdout: that is the log, and a log whose lines
        # arrive by luck is one nobody can diff against the last one.
        for n, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            i, label = futures[fut]
            v = verdicts[i] = fut.result()
            print(f"  [{n}/{len(chosen)}] {'?' if v.problem else '✓' if v.caught else '✗'} {i}. "
                  f"{label[:58]}   ({took[i]:.0f}s)", file=sys.stderr, flush=True)
    return verdicts, took


def parse_faults(text):
    """The numbers `--faults` hands on: `all`, or a comma-separated list, which may be empty."""
    if text.strip() == "all":
        return list(range(1, len(MUTATIONS) + 1))
    try:
        numbers = [int(p) for p in text.split(",")] if text.strip() else []
    except ValueError:
        raise SystemExit("--faults %r: expected `all`, or numbers as in 3,7,12" % text[:80])
    _in_the_list(numbers)
    return sorted(set(numbers))


def _in_the_list(numbers):
    out_of_range = sorted(i for i in numbers if not 1 <= i <= len(MUTATIONS))
    if out_of_range:
        raise SystemExit("no such mutation(s): %s (there are %d)"
                         % (", ".join(str(i) for i in out_of_range), len(MUTATIONS)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--only", nargs="*", type=int, metavar="K")
    ap.add_argument("--faults", metavar="LIST",
                    help="the faults the plan, its shards and --cover are about: `all`, or numbers "
                         "separated by commas, as --select chose them (default: all)")
    ap.add_argument("--shard", metavar="I/N",
                    help="run shard I of the N the plan has for --faults; together they are all of them")
    ap.add_argument("--cover", metavar="WORKFLOW",
                    help="check that workflow's shards cover every one of --faults, then exit")
    ap.add_argument("--shards", metavar="JSON",
                    help="with --cover: the shard list that actually ran (the plan job's "
                         "mutations-shards output), checked instead of the one the plan computes")
    ap.add_argument("--plan-shards", action="store_true",
                    help="print how many shards --faults need, as the lines $GITHUB_OUTPUT reads, "
                         "then exit")
    ap.add_argument("--select", action="store_true",
                    help="print the numbers of the faults this change can alter the answer of, one "
                         "per line, then exit (a pull request's question)")
    ap.add_argument("--base", metavar="REF",
                    help="the branch the change is compared with (default: the pull request's in "
                         "CI, or origin/main)")
    ap.add_argument("--check-anchors", action="store_true",
                    help="check every mutation still finds what it breaks, and that one this change "
                         "adds says what catches it, then exit")
    ap.add_argument("--write-catchers", action="store_true",
                    help="find what catches each fault that has no line (or those of --only) and "
                         "write the lines to scripts/catchers.d/<issue>.txt")
    ap.add_argument("--issue", type=int, metavar="N", help="with --write-catchers: the issue's number")
    ap.add_argument("--found", metavar="FILE",
                    help="write there the lines this run found for the faults that needed one")
    ap.add_argument("--join-catchers", metavar="DIR",
                    help="print the lines of every --found file in DIR as one, then exit")
    ap.add_argument("--jobs", type=int, default=None,
                    help="how many faults to inject at once (default: half the cores, at most 8)")
    ap.add_argument("--flake-check", metavar="N", type=int,
                    help="run the suite UNMUTATED N times at the concurrency of --jobs and "
                         "name every check that fails: a spurious red does not get lost, it "
                         "turns into a kill")
    ap.add_argument("--fast-layer", action="store_true",
                    help="with --flake-check: run tests/ alone N times, with one unmutated "
                         "suite per job running alongside for a shard's load, and name "
                         "every test that fails")
    args = ap.parse_args()

    if args.list:
        for i, (label, _) in enumerate(MUTATIONS, 1):
            print(f"  {i:2d}. {label}")
        return 0

    if args.check_anchors:
        return check_anchors(args.base)

    if args.join_catchers:
        return join_catchers(args.join_catchers)

    if args.shards is not None and not args.cover:
        raise SystemExit("--shards is the list a --cover run checks; give it with --cover")
    if args.faults is not None and args.only is not None:
        raise SystemExit("--only and --faults both pick what runs; use one")

    if args.fast_layer and not args.flake_check:
        raise SystemExit("--fast-layer is a way to run --flake-check; give it with --flake-check N")
    # The default is deliberately below the core count. The bound here is not
    # CPU, it is the disk: every worker copies the tree and the suite makes dozens
    # of temporary repositories inside its run, and this measurement once put
    # 38 GB into /tmp.
    jobs = args.jobs or max(1, min(8, (os.cpu_count() or 2) // 2))
    if args.flake_check:
        if args.fast_layer:
            return flake_check_fast(args.flake_check, jobs)
        return flake_check(args.flake_check, jobs)

    if args.only and args.shard:
        raise SystemExit("--only and --shard both pick what runs; use one")
    # What was asked for is settled FIRST, before any tree is copied or any suite
    # is run: spending minutes to then answer "there is no mutation 999999" is
    # backwards, and the suite's own guards run this file, so a suite that drives
    # the empty selections would sit in that recursion.
    if args.only is not None:
        # A selection that names nothing runs nothing and then prints
        # "0/0 faults caught (0%)" and exits 0 — a green run for a measurement
        # that never happened, in the file whose whole job is to say when that is
        # what happened.
        if not args.only:
            raise SystemExit("--only needs at least one mutation number")
        _in_the_list(args.only)
    faults = parse_faults("all" if args.faults is None else args.faults)
    lines = read_catchers()

    if args.select:
        chosen = select(base_commit(args.base) or _no_base(), lines)
        for i in sorted(chosen):
            print(i)
        print("%d of %d faults can answer differently after this change." % (
            len(chosen), len(MUTATIONS)), file=sys.stderr)
        return 0

    if args.cover:
        planned = None
        if args.shards is not None:
            # The list the plan job handed the matrix, as JSON: what actually
            # ran, and the only thing that proves the run and not just the file.
            try:
                planned = json.loads(args.shards)
            except ValueError:
                planned = None
            if not (isinstance(planned, list) and planned
                    and all(type(i) is int for i in planned)):
                raise SystemExit("--shards %r: expected the plan's JSON list of shard numbers, "
                                 "as in [1,2,3]" % args.shards)
        return cover(args.cover, faults, lines, planned)

    if args.plan_shards:
        return plan_shards(faults, lines)

    if args.write_catchers:
        if not args.issue or args.issue < 1:
            raise SystemExit("--write-catchers writes scripts/catchers.d/<issue>.txt: give --issue N")
        return write_catchers(args.issue, sorted(set(args.only or faults)), lines, jobs)

    if args.shard:
        faults = shard_faults(args.shard, faults, lines)
    elif args.only:
        faults = sorted(set(args.only))
    chosen = [(i, MUTATIONS[i - 1]) for i in faults]
    if not chosen:
        # A change no fault says anything about, which is an ordinary answer for
        # a docs-only one, and only `--faults` can give it: the empty selections
        # of the other arguments are refused above. Said out loud.
        print("No fault can answer differently after this change, so this run injects nothing. "
              "The list is unchanged and the weekly run on main still measures it whole.")
        return 0

    # Anchors are verified HERE, before anything is injected, against the tree as
    # it is on disk. This check lived inside `verify_install.sh` for one
    # afternoon and it was worse than not having it: the suite runs inside the
    # MUTATED copy, where the mutation being tested has just removed its own
    # anchor, so the check failed, the suite exited non-zero, and this file
    # recorded the mutation as KILLED — whether or not a single real check had
    # noticed the defect. Two mutations were caught surviving that way (the `pr`
    # gate and the `autonomy` field); both had been reported killed.
    #
    # A measurement whose instrument reports success for its own side effect is
    # not a weak measurement, it is a fabricated one — and this file exists to
    # say so about everything else.
    if check_anchors(args.base) != 0:
        return 1

    # …and the same question about the instrument itself, before the first
    # injection: a catcher that is already red measures nothing below.
    asked = list(dict.fromkeys(c for _, (label, _) in chosen for c in lines.get(label, [])))
    refused = catchers_baseline(asked)
    if refused:
        print("These catchers are red on an UNMUTATED copy of this tree, so every fault they are "
              "asked\nabout would count as caught without being examined. Nothing was injected:")
        for c, why in refused:
            print("  %s\n       %s" % (c.what if c.kind == "test" else "%s: %s" % (c.unit, c.what), why))
        return 1
    # The whole suite is asked for the faults with no line, and for one whose
    # catchers all stay green. Its own baseline is paid once, and only then.
    lock, answer = threading.Lock(), []

    def whole_suite_is_green():
        with lock:
            if not answer:
                answer.append(baseline() == 0)
            return answer[0]
    if any(not lines.get(label) for _, (label, _) in chosen) and not whole_suite_is_green():
        return 1

    # Name the slice in the output. A shard's log is a full green run to anyone
    # skimming it, and "193/193" is the only number worth reporting.
    of_all = f" — shard {args.shard}, of a list of {len(MUTATIONS)}" if args.shard else ""
    print(f"Injecting {len(chosen)} faults, {jobs} at a time{of_all}.")
    if not HAVE_PYTEST:
        print("pytest is not installed, so a fault with no line pays the whole suite: the fast "
              "layer answers a third of them in under a second and it is not here.")
    print()
    verdicts, _ = inject(chosen, lines, jobs, whole_suite_is_green)

    killed, survived, broken, to_write = 0, [], [], []
    for i, (label, _) in chosen:
        v = verdicts[i]
        if v.problem:
            broken.append((i, label, v.problem))
            print(f"  \033[33m?\033[0m  {i:2d}. {label}\n         {v.problem}")
            continue
        killed += v.caught
        if v.caught:
            print(f"  \033[32m✓\033[0m  {i:2d}. {label}")
        else:
            survived.append((i, label))
            print(f"  \033[31m✗\033[0m  {i:2d}. {label}  ← SURVIVED")
        for c in v.stale:
            print("         stale: this line of scripts/catchers.d/ stayed green: "
                  + _sibling("catchers").line_of(label, c))
        if v.hung:
            print("         %s; no catcher after it was asked" % v.hung)
        if v.caught and v.whole:
            if v.found is None:
                print("         caught by the whole suite, and no single check of it goes red alone")
            else:
                to_write.append(_sibling("catchers").line_of(label, v.found))
                print("         caught by the whole suite. The line to write:\n" + to_write[-1])
    if args.found:
        with open(args.found, "w", encoding="utf-8") as fh:
            fh.write("".join(ln + "\n" for ln in to_write))

    total = len(chosen) - len(broken)
    rate = (killed / total * 100) if total else 0
    print(f"\n{'─' * 60}")
    print(f"{killed}/{total} faults caught  ({rate:.0f}%){of_all}")
    if survived:
        print("\nThe suite cannot see these. Each one is a check that does not exist yet:")
        for i, label in survived:
            print(f"  {i:2d}. {label}")
    if broken:
        print("\nThese have no answer:")
        for i, label, why in broken:
            print(f"  {i:2d}. {label}: {why}")
    return 1 if (survived or broken) else 0


def _no_base():
    raise SystemExit("--select: there is no base branch to compare with here; give it with --base")


if __name__ == "__main__":
    sys.exit(main())
