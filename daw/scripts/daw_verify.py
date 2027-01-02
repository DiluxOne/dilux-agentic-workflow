#!/usr/bin/env python3
"""`daw verify`: the pull request check that recomputes a ticket's proof (#105).

    python3 .daw/scripts/daw.py verify [--branch NAME] [--repo DIR] [--json]

A ticket's proof is committed with it, in `daw/tickets/<ID>/` (#103): its
receipts, its journal, `history.md` and the config it recorded. This reads
them on the pull request's checkout and asks, of each, the question the hooks
asked when it was written, with the same code:

- `V0-no-ticket`: the branch names a ticket (`verify.allow-no-ticket` lets a
  branch that names none pass).
- `V1-receipt`: every receipt is the one its validator computes, run with
  `--check` on the committed artifact (same digest, file, tier, OpenSpec
  seal and, for a Spec, its `facts:` count, #152, its `tests:` count, #210,
  its `depends:` count, #118, and its `levels:` count, #251); `at:` and
  `asof:` are not compared, and SAST runs against today.
  A receipt that a later one of the same file replaced is `superseded`. The JSON receipts of `daw test` and of
  coverage are the bytes the journal's last witness names.
  `specs-applied.json` (#207) is the one the edge into CLOSEOUT wrote, for the ticket's change as it is archived.
- `V2-gate`: every receipt gate the state holds true has its receipt, and
  every receipt is witnessed by the journal and not spent.
- `V3-journal`: the journal's transitions are the state's history, the run
  replays through `validate()` as post mode replays it, and `history.md` is
  the journal's. Of a ticket opened with a type, no edge it stands on passed a
  gate it owes by the files it names (`daw_steps`, #260) and, once it entered
  CODE, by the ones its commits change (#284).
- `V4-config`: the recorded config is the one the state recorded, and the
  workspace commit it names exists at the forge with that organization file.
- `V5-legacy`: a ticket whose state is outside its folder is not verifiable
  (`verify.allow-legacy`, true by default, lets it pass).
- `V6-facts`: the facts the ticket's Spec rests on still hold, checked again
  when the merge base with the default branch moved (#152, `daw_facts`).
- `V6-family`: each `done` part of a split ticket's record (#107) has a merged
  pull request at the forge whose branch names the ticket. The record is read
  from the registry branch after a fetch; a repository with no registry
  remote (no `origin`, or a family member with no clone of its workspace
  beside it) is not applicable, and one that cannot be fetched is no verdict.
  Of a ticket split by part (#156), each part is asked by its own ticket: on a
  part's branch, each part it depends on has its own merge; on the parent's, no
  part is still open.
- `V7-specs`: for a ticket whose state has `specs: "daw"` (#209, `daw_specs`),
  its receipt recomputes at its own base, the archived change is the one that
  was applied, and `openspec/specs/` holds what the changes make of it at
  today's merge base; and the branch removed no test a description names (#212).
- `V8-contracts`: on the branch of a part (#156), the test of each contract it
  owns is in the checkout and not skipped, and so is the test of each one it
  uses whose owner is in this repository and is merged, or has to be before it.
  The test is looked up, never run: the repository's own CI runs it.
- `V9-screen`: of a ticket opened with a type, a screen its commits change (a
  file `tests.levels.e2e.asks` matches) has an e2e test, where that level is set
  up (#286, `daw_levels.screen_missing`).

It only reads the ticket: nothing in the working tree is written, the only
write is V6's `git fetch` of the registry branch into its tracking ref (refs
and objects under `.git`), the validators run with
`--check`, and the forge is asked through `forge.py`. A question nobody could
answer is NO VERDICT, which fails: nothing defaults to pass. Exit: 0 passed,
1 failed, 2 no verdict or unusable input. docs/CI.md says how to make it a
required check.
"""
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

import daw_config  # noqa: E402  (the one reader of the settings)
import daw_receipt  # noqa: E402
import daw_state  # noqa: E402  (the one resolver)
import daw_tickets  # noqa: E402  (the one reader of a ticket's record)
import forge  # noqa: E402

GRAPH = os.path.join(os.path.dirname(_HERE), "rules", "transition-graph.json")
PASS, FAIL, NO_VERDICT = "PASS", "FAIL", "NO VERDICT"
# Caches of a session that CI does not have, and does not need: the pull
# request it runs on is the `pr` gate's evidence, and the commit is the one
# checked out.
SKIPPED_RECEIPTS = ("pr-", "commit")
VALIDATOR_TIMEOUT = 300
_RECEIPT_NAME = re.compile(r"^([a-z]+)-validated-([0-9a-f]{12})$")


def _vt():
    """`validate-transition.py`, the hooks' judge, loaded once."""
    mod = sys.modules.get("daw_validate_transition")
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            "daw_validate_transition", os.path.join(_HERE, "validate-transition.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["daw_validate_transition"] = mod
        spec.loader.exec_module(mod)
    return mod


class Run:
    """The checks of one run, in order, and the tables printed along the way."""

    def __init__(self, as_json):
        self.as_json = as_json
        self.checks = []

    def add(self, rule, verdict, subject, reason=""):
        self.checks.append({"rule": rule, "verdict": verdict, "subject": subject,
                            "reason": reason})

    def table(self, text):
        # The validators' tables in full: on stdout for a person, on stderr
        # when stdout is the JSON a machine reads.
        stream = sys.stderr if self.as_json else sys.stdout
        stream.write(text if text.endswith("\n") else text + "\n")
        stream.flush()

    def failed(self):
        return [c for c in self.checks if c["verdict"] != PASS]

    def finish(self, ticket):
        bad = self.failed()
        result = "PASSED" if not bad else "FAILED (%d)" % len(bad)
        if self.as_json:
            print(json.dumps({"ticket": ticket, "checks": self.checks, "result": result},
                             indent=2, ensure_ascii=False))
        else:
            for c in self.checks:
                print("%s %s %s%s" % (c["verdict"], c["rule"], c["subject"],
                                      ": " + c["reason"] if c["reason"] else ""))
            print(result)
        if not bad:
            return 0
        return 1 if any(c["verdict"] == FAIL for c in bad) else 2


# ── the settings ─────────────────────────────────────────────────────────────

def _setting(effective, dotted):
    """A `verify.*` value of `effective`, or the schema's default when no
    level set one (no file at all is every default)."""
    value = daw_config._get(effective or {}, dotted)
    if value is None:
        value = daw_config._defaults(daw_config.load_schema(), "", {}).get(dotted)
    return value


def _live_settings(root):
    """The settings on this checkout's disk, for a branch with no ticket."""
    return daw_config._effective(daw_config.levels_for(root))[0]


# ── V1: every receipt is the one its validator computes ──────────────────────

def _receipt_fields(text):
    """`(file, {key: value})` of a committed receipt, `at:` dropped."""
    lines = text.splitlines()
    fields = {}
    for line in lines[1:]:
        key, sep, value = line.partition(": ")
        if not sep:
            fields.setdefault("?", []).append(line)
            continue
        if key != "at":
            fields[key] = value
    return (lines[0] if lines else ""), fields


def _artifact_of(root, ticket, gate, filename):
    """The repo-relative artifact a receipt of `gate` naming `filename` is
    for, looked up in the gates' own table; None when the gates look nowhere
    that name could be."""
    vt = _vt()
    if gate == "define" and filename == "proposal.md":
        found = vt._define_change(root, ticket)
        if found and not found[1]:
            import daw_change
            return daw_change.change_folder(root, found[0])
        return None
    for subdir, stem in vt.RECEIPT_ARTIFACTS[gate]["places"]:
        if filename == "%s-%s.md" % (stem, ticket):
            return "docs/daw/%s/%s" % (subdir, filename)
    return None


def _validator_env(branch):
    env = dict(os.environ)
    env[daw_state.DETACHED_BRANCH_ENV] = branch
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _check_receipt(run, root, ticket, branch, tier, today, name, rel):
    """V1 for one receipt; returns its gate, or None when it names none or a
    later receipt replaced it: V2 then asks nobody whether it was spent."""
    vt = _vt()
    m = _RECEIPT_NAME.match(name)
    gate = next((g for g, row in vt.RECEIPT_ARTIFACTS.items()
                 if m and row["receipt"] == m.group(1)), None)
    if gate is None:
        run.add("V1-receipt", FAIL, rel, "not a receipt any gate reads (`<prefix>-validated-"
                "<digest>`, the prefix one of %s)"
                % ", ".join(sorted(r["receipt"] for r in vt.RECEIPT_ARTIFACTS.values())))
        return None
    try:
        with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as fh:
            committed = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        run.add("V1-receipt", NO_VERDICT, rel, "cannot be read (%s)" % type(exc).__name__)
        return gate
    filename, fields = _receipt_fields(committed)
    artifact = _artifact_of(root, ticket, gate, filename)
    if artifact is None or not os.path.exists(os.path.join(root, *artifact.split("/"))):
        run.add("V1-receipt", FAIL, rel, "it names `%s`, which is not an artifact of ticket %s "
                "where the %s gate looks" % (filename, ticket, gate))
        return gate
    script = os.path.join(_HERE, vt.RECEIPT_ARTIFACTS[gate]["script"])
    argv = [sys.executable, "-B", script, artifact, "--check",
            "--tier", tier or fields.get("tier") or "FEATURE"]
    if gate == "sast":
        argv += ["--today", today.isoformat()]
    try:
        out = subprocess.run(argv, cwd=root, capture_output=True, text=True,
                             timeout=VALIDATOR_TIMEOUT, env=_validator_env(branch),
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        run.add("V1-receipt", NO_VERDICT, rel, "%s could not be run on %s (%s)"
                % (os.path.basename(script), artifact, type(exc).__name__))
        return gate
    run.table(out.stdout + (out.stderr if out.returncode not in (0, 2) else ""))
    if out.returncode == 2:
        refused = [ln.strip() for ln in out.stdout.splitlines() if ln.strip().startswith("❌")]
        run.add("V1-receipt", FAIL, rel, "%s fails on %s, which this receipt says passed: %s"
                % (os.path.basename(script), artifact, " · ".join(refused) or "see its table"))
        return gate
    computed = None
    for line in out.stdout.splitlines():
        if line.startswith("Receipt-check: "):
            try:
                computed = json.loads(line[len("Receipt-check: "):])
            except ValueError:
                computed = None
    if out.returncode != 0 or not isinstance(computed, dict):
        run.add("V1-receipt", NO_VERDICT, rel, "%s gave no receipt to compare (exit %d)"
                % (os.path.basename(script), out.returncode))
        return gate
    if computed.get("file") == filename and _superseded(root, ticket, name, computed.get("name")):
        run.add("V1-receipt", PASS, rel, "superseded by %s" % computed["name"])
        return None
    differs = []
    if computed.get("name") != name:
        differs.append("its name is %s, and the committed %s computes %s"
                       % (name, artifact, computed.get("name")))
    if computed.get("file") != filename:
        differs.append("it names `%s`, the validator `%s`" % (filename, computed.get("file")))
    for key in ("tier", "openspec", "facts", "tests", "depends", "levels"):
        if computed.get(key) != fields.get(key):
            differs.append("its `%s` is %s, the validator's %s"
                           % (key, json.dumps(fields.get(key)), json.dumps(computed.get(key))))
    extra = sorted(k for k in fields if k not in ("tier", "openspec", "asof", "facts", "tests",
                                                  "depends", "levels"))
    if extra:
        differs.append("it carries lines no validator writes (%s)" % ", ".join(extra))
    if differs:
        run.add("V1-receipt", FAIL, rel, "not the receipt its validator computes for %s: %s"
                % (artifact, "; ".join(differs)))
    else:
        run.add("V1-receipt", PASS, rel, "recomputed from %s" % artifact)
    return gate


def _superseded(root, ticket, name, newer):
    """Did the receipt `newer` replace `name`? It is another one, it is in the
    folder, and the journal witnessed it last."""
    if not newer or newer == name or not os.path.isfile(
            os.path.join(daw_state.receipts_dir(root, ticket), newer)):
        return False
    import daw_tests
    seen = [r.get("name") for r in daw_tests._journal(root, ticket)
            if r.get("record") == "receipt" and r.get("name") in (name, newer)]
    return name in seen and seen[-1] == newer


SCAN_RECEIPT = "impact-scan-validated-"
SPECS_RECEIPT = "specs-applied.json"
JSON_RECEIPT = re.compile(r"^test-(?:(?:red|green)-\d+|coverage(?:-base)?)\.json\Z")


def _check_scan_receipt(run, root, ticket, name, rel):
    """V1 for the impact scan's receipt (#152): it names the content of the
    scan the ticket's evidence holds, the one the PLAN → CODE edge accepted."""
    import impact_scan
    path = os.path.join(daw_state.evidence_dir(root, ticket), impact_scan.scan_name(ticket))
    try:
        with open(path, encoding="utf-8") as fh:
            content = fh.read()
    except (OSError, UnicodeDecodeError):
        run.add("V1-receipt", FAIL, rel, "the impact scan it validated, %s, is not in the "
                "ticket's evidence" % impact_scan.scan_name(ticket))
        return
    header = impact_scan.parse(content)["header"]
    why = (impact_scan.not_own_spec(header[0], ticket) if header
           else "the impact scan in the evidence has no `Spec:` header")
    if _superseded(root, ticket, name, impact_scan.receipt_name(content)):
        run.add("V1-receipt", PASS, rel, "superseded by %s" % impact_scan.receipt_name(content))
        return
    if impact_scan.receipt_name(content) != name:
        run.add("V1-receipt", FAIL, rel, "not the receipt of the impact scan in the ticket's "
                "evidence, which computes %s" % impact_scan.receipt_name(content))
    elif why:
        run.add("V1-receipt", FAIL, rel, why)
    else:
        run.add("V1-receipt", PASS, rel, "the digest of the impact scan in the evidence")


def _check_json_receipt(run, root, ticket, name, rel):
    """V1 for what `daw test` and coverage record (#114, #155): no validator
    computes it again, and the journal's last witness names its bytes."""
    import daw_tests
    if daw_tests.read_named(root, ticket, name) is None:
        run.add("V1-receipt", FAIL, rel, "the ticket's journal does not record these bytes: it was "
                "written or edited by hand, and only `daw test` writes it")
    else:
        run.add("V1-receipt", PASS, rel, "the bytes the journal witnesses")


def _check_specs_receipt(run, root, ticket, rel):
    """V1 for the receipt of the change applied on the way into CLOSEOUT (#207)."""
    import daw_specs
    try:
        why = daw_specs.receipt_problem(root, ticket, commits=True)
    except ask.CouldNotAsk as cannot:
        run.add("V1-receipt", NO_VERDICT, rel, "what the ticket owes is not known: %s" % cannot)
        return
    if why:
        run.add("V1-receipt", FAIL, rel, why)
    else:
        run.add("V1-receipt", PASS, rel, "the ticket's change, archived and as it was applied")


# ── V2: the gates the state claims have their receipts ───────────────────────

def _check_gates(run, root, ticket, state, receipts):
    vt = _vt()
    gates = state.get("gates") if isinstance(state.get("gates"), dict) else {}
    claimed = [g for g in vt.RECEIPT_GATES if gates.get(g) is True]
    vt.ASOF_RECHECKED = True        # V1 re-ran SAST against the day asked on
    try:
        for gate in claimed:
            try:
                reason = vt.GATE_EVIDENCE[gate](root, state)
            except Exception as exc:                     # noqa: BLE001
                run.add("V2-gate", NO_VERDICT, gate, "its evidence could not be judged (%s)"
                        % ask.told(exc))
                continue
            if reason:
                run.add("V2-gate", FAIL, gate, "the state claims it: " + reason)
            else:
                run.add("V2-gate", PASS, gate, "claimed, and its receipt names its artifact")
    finally:
        vt.ASOF_RECHECKED = False
    for name, rel, gate in receipts:
        why = vt._receipt_unwitnessed(root, name, ticket)
        if not why and gate:
            why = vt._receipt_spent(root, gate, name, ticket)
        if why:
            run.add("V2-gate", FAIL, rel, why)
    if not claimed and not receipts:
        run.add("V2-gate", PASS, ticket, "no receipt gate claimed and no receipt to witness")
    elif not any(c["rule"] == "V2-gate" and c["verdict"] != PASS for c in run.checks):
        if receipts:
            run.add("V2-gate", PASS, "%d receipt(s)" % len(receipts),
                    "each witnessed by the journal and not spent")


# ── V6: the Spec's facts still hold against the default branch (#152) ───────

def _check_facts(run, root, ticket):
    """`daw_facts.refusal`, the answer the gates out of CODE and VERIFY give."""
    try:
        import daw_facts
        if not daw_facts.applies(root, ticket):
            run.add("V6-facts", PASS, ticket, "its Spec states no facts checked under #152")
            return
        why = daw_facts.refusal(root, ticket)
    except Exception as exc:                             # noqa: BLE001
        run.add("V6-facts", NO_VERDICT, ticket, "the facts could not be checked again (%s)"
                % ask.told(exc))
        return
    if why:
        run.add("V6-facts", FAIL, ticket, why)
    else:
        run.add("V6-facts", PASS, ticket, "the facts the Spec rests on still hold against the "
                "default branch")


# ── V7: the descriptions are what the changes make of them (#209) ───────────

def _check_specs(run, root, ticket, state):
    """`daw_specs.verify_findings`, for a ticket the step into CLOSEOUT is for;
    any other gets no row."""
    try:
        import daw_specs
        state = daw_specs.carried(state)
        if not daw_specs.applies(state):
            return
        rows = daw_specs.verify_findings(root, ticket, state)
    except Exception as exc:                             # noqa: BLE001
        run.add("V7-specs", NO_VERDICT, ticket, "the descriptions could not be recomputed (%s)"
                % ask.told(exc))
        return
    for verdict, subject, reason in rows:
        run.add("V7-specs", verdict, subject, reason)


# ── V3: the journal is the state's history, and replays ──────────────────────

def _arrow(entry):
    return "%s → %s" % (entry.get("from"), entry.get("to"))


def _check_journal(run, root, ticket, state, state_path):
    vt = _vt()
    rel_journal = "%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.TICKET_JOURNAL)
    if not os.path.isfile(daw_state.ticket_journal_path(root, ticket)):
        run.add("V3-journal", FAIL, rel_journal, "missing: the ticket's record of its "
                "transitions is committed with it, and this branch has none")
        return
    entries = vt._journal_entries(state_path)
    history = [e for e in (state.get("history") or []) if isinstance(e, dict)]
    start = 0
    if entries:
        start = next((i for i, e in enumerate(history) if vt._same_entry(e, entries[0])), None)
        if start is None:
            run.add("V3-journal", FAIL, rel_journal, "its first transition (%s) is not in the "
                    "state's history" % _arrow(entries[0]))
            return
    held = history[start:]
    for i in range(max(len(held), len(entries))):
        mine = held[i] if i < len(held) else None
        rec = entries[i] if i < len(entries) else None
        if mine is not None and rec is not None and vt._same_entry(mine, rec):
            continue
        if rec is None or (mine is not None and not any(vt._same_entry(mine, e)
                                                       for e in entries[i:])):
            run.add("V3-journal", FAIL, "transition %d" % (start + i + 1),
                    "the state's history holds %s, and %s does not record it: a transition "
                    "was removed from the journal, or added to the state by hand"
                    % (_arrow(mine), rel_journal))
        else:
            run.add("V3-journal", FAIL, "transition %d" % (start + i + 1),
                    "%s records %s, which the state's history does not hold"
                    % (rel_journal, _arrow(rec)))
        return
    try:
        graph = vt.graph_for(GRAPH, {"graph": vt.run_graph(state)})
        vt.replay_run(state_path, graph, state)
        # What each edge passed, computed again from the committed documents and
        # from the files the commits change (#284), and that every gate it asked
        # for was earned (#260).
        why = (vt.journal_differs(state_path, state)
               or vt.standing_refusal(root, state, graph, commits=True)
               or vt.standing_unearned(state, graph))
    except vt.Block as why:
        run.add("V3-journal", FAIL, daw_state.display(state_path),
                "the run does not replay: %s" % why)
        return
    except Exception as exc:                             # noqa: BLE001
        run.add("V3-journal", NO_VERDICT, daw_state.display(state_path),
                "the replay could not reach a verdict (%s: %s)" % (type(exc).__name__, exc))
        return
    if why:
        run.add("V3-journal", FAIL, daw_state.display(state_path), why)
        return
    differs = vt.history_disagrees(state_path)
    if differs:
        run.add("V3-journal", FAIL, "%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.HISTORY),
                differs)
        return
    run.add("V3-journal", PASS, rel_journal, "%d transition(s), the state's history, replayed"
            % len(entries))


# ── V4: the recorded config ──────────────────────────────────────────────────

def _check_config(run, root, ticket, state):
    """V4; returns the recorded effective settings, or None."""
    rel = os.path.relpath(daw_state.config_path(root, ticket), root).replace(os.sep, "/")
    try:
        effective = daw_config.verify_record(root, ticket, state.get("config"))
    except daw_config.Invalid as why:
        run.add("V4-config", FAIL, rel, str(why))
        return None
    try:
        with open(daw_state.config_path(root, ticket), encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError) as exc:
        run.add("V4-config", NO_VERDICT, rel, "cannot be read (%s)" % type(exc).__name__)
        return effective
    ws = rec.get("workspace") if isinstance(rec, dict) else None
    if not ws:
        run.add("V4-config", PASS, rel, "the config the state recorded; no workspace")
        return effective
    # `verify_record` compares only the record's `sha` with the state's, so a
    # `workspace` edited into a ticket that recorded none reaches here.
    if not isinstance(ws, dict) or not isinstance(ws.get("slug"), str) \
            or not isinstance(ws.get("sha"), str):
        run.add("V4-config", FAIL, rel, "its `workspace` is not `{slug, sha}`: it was edited "
                "after it was written")
        return effective
    slug, sha = ws["slug"], ws["sha"]
    got = forge.file_at_commit(slug, daw_config.CONFIG.replace(os.sep, "/"), sha, root)
    if got is forge.NO_VERDICT:
        run.add("V4-config", NO_VERDICT, "%s@%s" % (slug, sha),
                "the forge could not be asked for the workspace commit the ticket recorded "
                "(or the token cannot read %s: a private workspace needs a token that "
                "can), so nothing says it exists" % slug)
    elif got is forge.NO_COMMIT:
        run.add("V4-config", FAIL, "%s@%s" % (slug, sha),
                "the forge says the workspace has no commit %s, which %s says the "
                "organization's config was read at" % (sha, rel))
    elif got.get("text") != ((rec.get("organization") or {}).get("text")):
        run.add("V4-config", FAIL, "%s@%s" % (slug, sha),
                "the workspace's %s at that commit is not the organization text %s recorded"
                % (daw_config.CONFIG, rel))
    else:
        run.add("V4-config", PASS, rel, "the config the state recorded, and the workspace's "
                "file at %s@%s" % (slug, sha))
    return effective


# ── the run ──────────────────────────────────────────────────────────────────

def _registry(root):
    """Fetch the registry: `(its tracking ref, None)`, the ref None when it has no
    record yet, or `(None, (verdict, why))` when V6-family cannot be asked of it.
    Once per run and before the receipts are computed again: F-PRD-05 reads a
    part's row there (#156)."""
    try:
        remote, ref = daw_tickets.registry(root)
    except daw_tickets.NoClone as why:
        # A family member's checkout with no workspace clone beside it (CI, as
        # a rule) has no registry remote to read: as with no remote at all, V6
        # does not apply, rather than failing every ticket of every member.
        # docs/CI.md says how to clone the workspace there to have it checked.
        return None, (PASS, "no registry remote: not applicable (%s)" % why)
    except daw_tickets.Failed as why:
        return None, (NO_VERDICT, "the registry cannot be named: %s" % why)
    try:
        there = remote != "origin" or ask.remote_url(root) is not None
    except ask.CouldNotAsk as why:
        return None, (NO_VERDICT, "the registry's remote is not known: %s" % why)
    if not there:
        return None, (PASS, "no registry remote: not applicable")
    try:
        return ref if daw_tickets.fetch(root, remote, ref) else None, None
    except daw_tickets.Failed as why:
        return None, (NO_VERDICT, str(why))


def _check_family(run, root, ticket, registry=None):
    """V6-family (#107): each `done` part of a split ticket has its merge at
    the forge. The record is read from the registry's tracking ref after a
    fetch (`registry`, `_registry`'s answer); a hand-pushed record that says
    `done` is asked again here."""
    ref, cannot = registry or _registry(root)
    if cannot:
        run.add("V6-family", cannot[0], ticket, cannot[1])
        return
    try:
        rec = daw_tickets.load(root, ticket, ref) if ref else None
        part = daw_tickets.part_of(root, ticket, ref) if ref and rec is None else None
    except daw_tickets.Failed as why:
        run.add("V6-family", NO_VERDICT, ticket, str(why))
        return
    except daw_tickets.Invalid as why:
        run.add("V6-family", FAIL, ticket, "its record breaks its schema: %s" % why)
        return
    if part:
        _check_before(run, root, ticket, *part)
        return
    if not daw_tickets.is_split(rec):
        run.add("V6-family", PASS, ticket, "its record has no split: not a family")
        return
    done = [p for p in rec["parts"] if p["status"] == "done"]
    for p in done:
        _check_merge(run, root, p["repo"], p.get("ticket", ticket), p.get("ticket", p["repo"]),
                     "`done`, and", "`done` with no merge in %s" % p["repo"])
    still = [p["part"] for p in daw_tickets.open_parts(rec)]
    if still:
        run.add("V6-family", FAIL, ticket, "its parts %s are not over, and it stays open, with no "
                "code of its own, until they are" % ", ".join(still))
    elif not done:
        run.add("V6-family", PASS, ticket, "%d part(s), none done yet" % len(rec["parts"]))


def _check_merge(run, root, slug, ticket, subject, merged, missing):
    """One line of V6-family: has a pull request naming `ticket` merged in `slug`?"""
    why = []
    pr = forge.merged_pr_for(slug, ticket, cwd=root, why=why)
    if pr is forge.NO_VERDICT:
        run.add("V6-family", NO_VERDICT, subject, "the forge could not be asked: %s"
                % (why[0] if why else "no reason given"))
    elif pr is None:
        run.add("V6-family", FAIL, subject, "%s: no merged pull request names %s"
                % (missing, ticket))
    else:
        run.add("V6-family", PASS, subject, "%s the forge names its merge, #%s" % (merged, pr))


def _check_before(run, root, ticket, rec, row):
    """V6-family on a part's branch: each part it depends on has its own merge."""
    before = [p for p in rec["parts"] if p["part"] in row["depends"]]
    for p in before:
        _check_merge(run, root, p["repo"], p["ticket"], p["ticket"],
                     "%s depends on it, and" % ticket,
                     "%s depends on it, and it has not merged in %s" % (ticket, p["repo"]))
    if not before:
        run.add("V6-family", PASS, ticket, "the part `%s` of %s waits on no other part"
                % (row["part"], rec["id"]))


# ── V8: the tests of the contracts a part owns or uses (#156) ───────────────

def _check_contracts(run, root, ticket):
    """V8-contracts, from the registry as `_check_family` last fetched it. A
    registry nobody could read has its line there, and no second one here."""
    try:
        found = daw_tickets.part_of(root, ticket)
    except (daw_tickets.Failed, daw_tickets.Invalid):
        return
    if found is None:
        return
    rec, row = found
    parts = {p["part"]: p for p in rec["parts"]}
    mine = [c for c in rec.get("contracts") or [] if row["part"] in [c["owner"]] + c["used"]]
    for contract in mine:
        owner = parts[contract["owner"]]
        subject = "`%s`" % contract["name"]
        if owner["repo"] != row["repo"]:
            run.add("V8-contracts", PASS, subject, "its test, %s, is in %s, where %s owns it"
                    % (contract["test"], owner["repo"], owner["ticket"]))
        elif not (owner is row or owner["status"] == "done" or owner["part"] in row["depends"]):
            run.add("V8-contracts", PASS, subject, "its test, %s, is %s's to bring, which has not "
                    "merged" % (contract["test"], owner["ticket"]))
        else:
            verdict, why = _test_there(root, contract["test"])
            run.add("V8-contracts", verdict, subject, "its test, %s, %s" % (contract["test"], why))
    if not mine:
        run.add("V8-contracts", PASS, ticket, "the part `%s` of %s owns no contract and uses none"
                % (row["part"], rec["id"]))


def _test_there(root, test):
    """(verdict, why): is the test `path::name` in this checkout, and not skipped?"""
    import daw_tests
    what, why = daw_tests.looked_up(root, test)
    return {daw_tests.THERE: PASS, daw_tests.UNREAD: NO_VERDICT}.get(what, FAIL), why


# ── V9: a changed screen has its e2e test (#286) ────────────────────────────

def _check_screen(run, root, ticket, state):
    """`daw_levels.screen_missing`, the answer the edge out of VERIFY gives, of
    the commits alone and in any phase. A ticket of version 1 gets no row."""
    try:
        import daw_levels
        vt = _vt()
        if vt.graph_of_type(vt._run_tier(state)) != "2":
            return
        why = daw_levels.screen_missing(root, state, commits=True)
    except Exception as exc:                             # noqa: BLE001
        run.add("V9-screen", NO_VERDICT, ticket, "whether a changed screen has its e2e test is not "
                "known (%s)" % ask.told(exc))
        return
    if why:
        run.add("V9-screen", FAIL, ticket, why)
    else:
        run.add("V9-screen", PASS, ticket, "no screen its commits change lacks an e2e test, as "
                "`tests.levels.e2e` asks for one")


def verify(root, branch, as_json=False, today=None):
    root = os.path.abspath(root)
    today = today or datetime.date.today()
    run = Run(as_json)
    try:
        branch = branch or daw_state.current_branch(root)
    except ask.CouldNotAsk as why:
        run.add("V0-no-ticket", NO_VERDICT, "HEAD", "which ticket this is of is not known: %s" % why)
        return run.finish(None)
    if branch:
        # The validators, and the resolver here, read the ticket from the
        # branch; a CI checkout is detached and names none of its own.
        os.environ[daw_state.DETACHED_BRANCH_ENV] = branch
    ticket = daw_state.branch_ticket(root, branch) if branch else None
    # A branch that names a ticket with a folder is verified, whatever else
    # the checkout holds: an open legacy state beside it must not turn the
    # check into "not verifiable" and let the folder through unread.
    if not ticket and daw_state._legacy_open(root):
        try:
            allowed = _setting(_live_settings(root), "verify.allow-legacy")
        except daw_config.Invalid as why:
            run.add("V5-legacy", NO_VERDICT, daw_state.LEGACY_STATE,
                    "the settings cannot be read: %s" % why)
            return run.finish(None)
        run.add("V5-legacy", PASS if allowed is True else FAIL, daw_state.LEGACY_STATE,
                "a legacy ticket, whose state is outside daw/tickets/: not verifiable%s"
                % (" (allowed by verify.allow-legacy)" if allowed is True
                   else ", and verify.allow-legacy is false"))
        return run.finish(None)
    if not ticket:
        try:
            allowed = _setting(_live_settings(root), "verify.allow-no-ticket")
        except daw_config.Invalid as why:
            run.add("V0-no-ticket", NO_VERDICT, branch or "HEAD",
                    "the settings cannot be read: %s" % why)
            return run.finish(None)
        subject = "`%s`" % branch if branch else "a detached HEAD (pass --branch)"
        run.add("V0-no-ticket", PASS if allowed is True else FAIL, subject,
                "names no ticket with a folder in daw/tickets/%s"
                % (" (allowed by verify.allow-no-ticket)" if allowed is True
                   else ", so there is nothing to verify; verify.allow-no-ticket is false"))
        return run.finish(None)
    run.add("V0-no-ticket", PASS, "`%s`" % branch, "names ticket %s" % ticket)
    run.add("V5-legacy", PASS, ticket, "its state is in its folder")
    state_path = daw_state.ticket_path(root, ticket)
    try:
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
        if not isinstance(state, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as exc:
        run.add("V3-journal", NO_VERDICT, daw_state.display(state_path),
                "the state cannot be read (%s)" % exc)
        return run.finish(ticket)
    tier = state.get("tier") or next((e.get("tier") for e in reversed(state.get("history") or [])
                                      if isinstance(e, dict) and e.get("tier")), None)
    folder = daw_state.receipts_dir(root, ticket)
    registry = _registry(root)
    receipts = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if name.startswith(SKIPPED_RECEIPTS):
            continue
        rel = "%s/%s/%s/%s" % (daw_state.TICKETS, ticket, daw_state.RECEIPTS, name)
        if name.startswith(SCAN_RECEIPT):
            _check_scan_receipt(run, root, ticket, name, rel)
            receipts.append((name, rel, None))
            continue
        if name == SPECS_RECEIPT:
            _check_specs_receipt(run, root, ticket, rel)
            receipts.append((name, rel, None))
            continue
        if JSON_RECEIPT.match(name):
            _check_json_receipt(run, root, ticket, name, rel)
            receipts.append((name, rel, None))
            continue
        gate = _check_receipt(run, root, ticket, branch, tier, today, name, rel)
        receipts.append((name, rel, gate))
    if not receipts:
        run.add("V1-receipt", PASS, ticket, "no receipt to recompute")
    _check_gates(run, root, ticket, state, receipts)
    _check_facts(run, root, ticket)
    _check_specs(run, root, ticket, state)
    _check_journal(run, root, ticket, state, state_path)
    _check_config(run, root, ticket, state)
    _check_family(run, root, ticket, registry)
    _check_contracts(run, root, ticket)
    _check_screen(run, root, ticket, state)
    return run.finish(ticket)


def main(args):
    """`daw verify`, from `daw.py`'s parsed arguments."""
    today = None
    if args.today:
        try:
            today = datetime.date.fromisoformat(args.today)
        except ValueError:
            print("daw verify: --today %r is not YYYY-MM-DD" % args.today, file=sys.stderr)
            return 2
    if not os.path.isdir(args.repo):
        print("daw verify: %s is not a directory" % args.repo, file=sys.stderr)
        return 2
    return verify(args.repo, args.branch, args.json, today)
