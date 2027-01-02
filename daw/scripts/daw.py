#!/usr/bin/env python3
"""`daw`: one command, one subcommand per job.

    python3 .daw/scripts/daw.py report <TICKET> [--json] [--repo DIR]
    python3 .daw/scripts/daw.py config show [--json] [--repo .] [--workspace DIR]
    python3 .daw/scripts/daw.py test red|green <BLOCK> [--repo .]
    python3 .daw/scripts/daw.py take <TICKET> --session <ID> [--orphan] [--repo .]
    python3 .daw/scripts/daw.py release <TICKET> --session <ID> [--repo .]
    python3 .daw/scripts/daw.py run <TICKET> [--tool <adapter>] [--until <PHASE>] [--repo .]
    python3 .daw/scripts/daw.py blocks <TICKET> --session <ID> [--tool <adapter>] [--repo .]
    python3 .daw/scripts/daw.py verify [--branch NAME] [--repo DIR] [--json]
    python3 .daw/scripts/daw.py new --type <TYPE> --title "<title>" [--issue N] [--notes FILE]
                                    [--autonomy step-by-step|autopilot] [--repo .]
    python3 .daw/scripts/daw.py notes <TICKET>[<part>] [--repo .]
    python3 .daw/scripts/daw.py list [--mine] [--owner WHO] [--phase P] [--status S]
                                     [--tier T] [--blocked] [--blocked-by <TICKET>]
                                     [--json] [--repos A,B,C] [--repo .]
    python3 .daw/scripts/daw.py split <ID> --from <plan.json> [--check] [--root .]
    python3 .daw/scripts/daw.py split <ID> --keep "<why>" [--root .]
    python3 .daw/scripts/daw.py part <ID> <part|repo> --status <status> [--root .]
                                     [--give AC-NN=<part>]… [--drop "AC-NN=<reason>"]…
                                     [--reason "<text>"]
    python3 .daw/scripts/daw.py contract <ID> "<name>" [--shape "<text>"] [--owner <part>]
                                         [--test <path>::<name>] --reason "<text>" [--root .]
    python3 .daw/scripts/daw.py whole <ID> [--close] [--root .]
    python3 .daw/scripts/daw.py park <TICKET> (--question "<text>" | --go-back
                                               | --approval arrow|commit|merge) [--repo .]
    python3 .daw/scripts/daw.py unpark <TICKET> (--answer "<text>" | --approve) [--repo .]
    python3 .daw/scripts/daw.py block <TICKET> --by <TICKET> [--repo .]
    python3 .daw/scripts/daw.py unblock <TICKET> --by <TICKET> [--repo .]
    python3 .daw/scripts/daw.py explore [propose --file <json> | approve [<n> …] | end] [--repo .]
    python3 .daw/scripts/daw.py specs apply [--repo .]
    python3 .daw/scripts/daw.py steps --type FEAT|BUG|DOC|TASK [--file <path>]…
                                      [--owe <step>]… [--repo .]
    python3 .daw/scripts/daw.py steps <TICKET> [--repo .]

`specs apply` (#208) writes the descriptions of `openspec/specs/` that the
branch's ticket touches again, over what is there after the branch took the
default branch, also in a merge git left in conflict. It stages what it writes
and commits nothing. The rules are `daw_specs.py`'s. Exit: 0 = written, or
already so · 2 = refused, with the reason on stderr and nothing written.

`steps` prints the steps a change owes (#258), one row each: the step, the rule
that asks for it and, when a path does, that path. `--file` is a path from the
repository's root, and `--owe` adds a step; no flag takes one away. With no
`--file`, what a file could still ask for is shown as decided later. Of a
ticket opened with a type it prints what that ticket owes (#260), by the files
its box, its cause and its Spec name and the config it recorded. The rules are
`daw_steps.py`'s, and docs/INSTALL.md has the table. Exit: 0 = printed · 2 =
the ticket, the config or the built-in rules cannot be read.

`explore` holds the rules of `/daw-explore` (#160), `daw_explore.py`'s: it
keeps the proposed tickets in `.daw-work/explore/` (gitignored) and creates
only the ones the person approves, through `daw new`'s writer. An empty
approve, or `end`, creates nothing. Exit: 0 = done · 2 = refused.

`test red <BLOCK>` runs the block's Required tests with the command
`tests.local` names and requires each to exist and fail; `test green <BLOCK>`
runs them and then the whole suite, and requires both to pass. Each writes its
receipt in the ticket's `receipts/` (`daw_tests`, #114). Exit: 0 = the receipt
is written · 2 = refused · 3 = skipped, the command could not start.

`take` makes a ticket this session's on origin, and `release` clears its owner
(#104); the rules, the heartbeat and the lease are `daw_lease.py`'s. Exit: 0 =
done · 2 = refused, with the reason and the remedies on stderr.

`blocks` implements the blocks of the ticket's spec in CODE, up to
`parallel.blocks` at once, each in a headless run and a worktree of its own
(`daw_blocks`, #118). Started again, it goes on from what is integrated. Exit:
0 = every block is integrated · 1 = it ended before, and says why (a park, a
commit's approval, a stop) · 2 = refused · 3 = the session implements them one
by one (`parallel.blocks` is 1, or the spec declares no order).

`new` allocates a ticket's ID and pushes its record, `daw/tickets/<ID>.md`, to
the registry branch `daw/tickets` (#106, docs/TICKET-RECORDS.md): the next
number under `tickets.id-source: counter`, the issue it opens on the forge
under `issue`, or the issue `--issue` names. It prints the ID on its first
line. Exit: 0 = recorded · 2 = nothing was allocated (the reason on stderr).
The work is `daw_tickets`'s, the one writer of a record. `--notes FILE` (a
regular file of this checkout, UTF-8) is written as `daw/tickets/notes/<ID>.md` in the record's
own commit; `notes <TICKET>` fetches the registry and prints them (exit 1 when
the ticket has none), so DEFINE starts from them on any clone (#160). `notes
<TICKET><part>` (`FEAT-009a`) prints a part of a split ticket: its row, the
contracts it owns or uses, the test of the whole flow when it carries it, and the
text of its criteria (#156).

`split` writes a ticket's parts into its record, each with its criteria, its
repository and its own ticket, and copies the PRD beside it, in one commit
(#156). `--from` names the plan, a JSON file of this checkout; `--check` runs
the same checks, prints the split and writes nothing. The plan names the test of
the whole flow and the last part, which carries it; only a DOC ticket may have none
(#157). The plan and its rules are `daw_split.py`'s. It is refused when the record is
already split. Exit: 0 = written, or it could be · 2 = refused (the fault on stderr),
nothing pushed.
`--keep "<why>"` is a person's answer that a ticket over `split.criteria` or
`split.modules` stays whole: it writes the reason in the proposal's Impact and a
record in the ticket's journal, in DEFINE and never in a run, and pushes nothing.

`part` sets one part's status in the record, named by its letter, or by its
repository in a record split by repository (#107): `pending`, `active`,
`dropped: <why>`, or `done`, written only when the forge
names a merged pull request of that repository whose branch names the ticket,
or the part's own. A part with a letter is dropped once each of its criteria has
a destination: `--give AC-02=b`, another open part, or `--drop "AC-03=<reason>"`,
which a run may not say. The criteria left are named. It is refused while an
open part uses a contract the part owns, and when a part goes over
`split.criteria` with no `--reason`. Exit: 0 = written · 2 = refused (the
reason on stderr).

`contract` corrects one contract of a ticket split by part, its shape, its
owner or its test, in the row every part reads, with the reason beside it, and
prints the parts that own or use it. It is a person's: a run is refused. The
rules of both are `daw_split.py`'s. Exit: 0 = written · 2 = refused (the reason
on stderr).

`whole` looks at a split ticket's PRD with its parts together (#157): at the tip
of the default branch, with every part merged, it runs the test of each criterion
of this repository's parts, and that of the whole flow when one of them carries it,
and writes the result in the record, with `Closed` once every criterion of the ticket
and the whole flow have one that is met, whatever repository it is of. The criteria
that are not met go to one more part, which opens, or those of the part that carries
the whole flow when it alone is not met; after two such parts none opens, and the
ticket is parked with `gate-limit`. `--close` runs no test, from any checkout: it asks
the forge what merged and closes from the results recorded, or is refused naming what
is missing and where. The rules are `daw_whole.py`'s. Exit: 0 = everything asked here
is met, or it is closed · 1 = something is not, and it is recorded · 2 = refused or no
verdict (the reason on stderr), and nothing is written.

`park` records why a ticket waits on a person (#109): a DEFINE question, or the
go-back proposal in `.daw-work/goback-proposal.txt`. It writes `parked` in the
ticket's state and a journal record, commits only the ticket's folder and
pushes it. While it is parked, every forward transition is refused naming the
reason. `unpark` journals the answer (or the approval of the go-back), clears
`parked`, commits and pushes; the next session reads the answer from the
journal. `unpark` is a person's command: the hook refuses it in the agent's
shell. The rules are `daw_park.py`'s. Exit: 0 = done · 2 = refused, with the
reason on stderr.

`block` writes that a ticket waits on another in its record, and `unblock`
takes the link out (#154). `unblock` is a person's command, like `unpark`: the
hook refuses it in the agent's shell, and both refuse inside a run. The rules,
and the one function that says whether a ticket is blocked, are
`daw_blockers.py`'s. Exit: 0 = the record says so · 2 = refused, with the
reason on stderr.

`config show` prints the effective settings, one `key: value  (level)` line
each, where the level is `organization`, `repository`, `user` or `default` (the
schema's). `--json` prints `{"key": {"value": …, "level": …}}`. `--workspace`
names the workspace whose `.daw/config.yml` is the organization level; without
it the repository's own file is. The reading is `daw_config`'s, the one reader.
Exit: 0 = printed · 2 = the config cannot be read (the reason on stderr).

`verify` is the pull request check of a repository that uses DAW: it
recomputes the ticket's proof committed in `daw/tickets/<ID>/` and prints each
validator's table, one line per check (rules V0 to V8) and `PASSED` or
`FAILED (n)`. It only reads. Exit: 0 = passed · 1 = failed · 2 = no verdict.
`daw_verify.py` holds it, and docs/CI.md says how to make it required.

`list` prints every ticket of the workspace, one row per part (#108): its ID,
title, tier, repository, phase and owner, the part's status, what the ticket
waits on (#154) and why a row is unknown, read from the registry branch and from each part's ticket branch at
origin; `--repos a,b` gives the same view over several standalone
repositories' own registries. It only reads; `daw_list.py` holds it, and docs/TICKET-RECORDS.md
says what each column means. Exit: 0 = printed · 2 = the registry cannot be
read (the reason on stderr).

`run` (#112) takes a ticket, runs its phases headless with the tool `--tool`
or `run.tool` names, one fixed prompt per phase, and releases it at the end;
every run is an `attempt` in the ticket's journal, and a park, a limit, a
failure, a lost reservation or `.daw-stop` ends it. The rules are
`daw_run.py`'s, and docs/HEADLESS.md says what a run may do. Exit: 0 = the
run ended (how, and any park, on stdout and stderr) · 1 = a park the run
needed (an approval, a credential found, a time-out) did not land, and the
ticket is not parked · 2 = refused before any tool started.

`report` is the first: where a ticket's time went, read from what the hooks
recorded (docs/MEASURING.md), each headless run under "Runs", the model of each
role under "Models", and what kept the tool's model under "Not chosen". The later
roadmap command (`worker`) is a subparser of this same entry point, on the
shape `ticket_worktree.py` uses.

**The report only reads.** It opens the ticket's state and `.daw-journal.jsonl`,
never writes either, and the ticket id is matched as a string against records,
never used as a path.

What it can say is what was recorded, and it says the difference:
- a figure the tool's hooks cannot measure (its session record says so, or
  there is no session record at all) is "not measured", never 0;
- a record with no `at` (written before records carried one) is counted as
  untimed and left out of every total, and the totals say how many.
"""
import argparse
import importlib.util
import json
import os
import sys
from collections import OrderedDict
from datetime import datetime, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
_GRAPH = os.path.join(os.path.dirname(_HERE), "rules", "transition-graph.json")

JOURNAL = ".daw-journal.jsonl"
NOT_MEASURED = "not measured"
MEASURES = ("human_wait", "subagents", "model")
WHY = {
    "human_wait": "human wait: the tool's hooks expose no event at the end of the agent's "
                  "turn or at the person's next prompt",
    "subagents": "subagents: the tool's hooks do not see the subagent call",
    "model": "model: the tool's hook input does not name the model",
}


# ── Reading ──────────────────────────────────────────────────────────────────

def _secs(stamp):
    """Seconds since the epoch for an ISO-8601 UTC stamp, or None."""
    if not isinstance(stamp, str):
        return None
    try:
        return int(datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        return None


def _is_transition(rec):
    return isinstance(rec, dict) and "from" in rec and "to" in rec


def _read_journal(repo, ticket=None):
    """The root journal's records, then the ticket's own `journal.jsonl` (#103),
    where its transitions, receipts and turns are written on its branch. A
    transition the two share (the root keeps a mirror line) is counted once
    by `build`."""
    out = _read_journal_file(os.path.join(repo, JOURNAL))
    if ticket and _daw_state().ticket_id_ok(ticket):
        out += _read_journal_file(_daw_state().ticket_journal_path(repo, ticket))
    return out


def _read_journal_file(path):
    out = []
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return out
    for line in raw.splitlines():
        try:
            rec = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _daw_state():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import daw_state
    return daw_state


def _state_file(repo, ticket=None):
    """The ticket's own file when this checkout has it, else what the resolver
    finds (the open ticket's, or a legacy file's)."""
    ds = _daw_state()
    cands = []
    if ticket and ds.ticket_id_ok(ticket):
        cands.append(ds.ticket_path(repo, ticket))
    cands += [ds.state_path(repo), ds.legacy_path(repo)]
    return next((c for c in cands if os.path.isfile(c)), cands[0])


def _read_history(repo, ticket=None):
    try:
        with open(_state_file(repo, ticket), encoding="utf-8") as fh:
            state = json.load(fh) or {}
        hist = state.get("history") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [e for e in hist if isinstance(e, dict)]


def _backward_edges(tier, version=None):
    """The edges that carry `clears` for `tier`, in the version of the graph its
    ticket walks (#259): the corrective loops."""
    try:
        spec = importlib.util.spec_from_file_location(
            "daw_vt_report", os.path.join(_HERE, "validate-transition.py"))
        vt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vt)
        edges = vt._effective_edges(vt.graph_for(_GRAPH, {"graph": version}), tier)
    except Exception:                                         # noqa: BLE001
        return set()
    return {k for k, v in edges.items() if isinstance(v, dict) and v.get("clears")}


# ── The model ────────────────────────────────────────────────────────────────

class NoTicket(Exception):
    pass


def _overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0))


def build(repo, ticket):
    """Everything the report says about `ticket`, as one dict (the --json form)."""
    journal = _read_journal(repo, ticket)
    seen, transitions = set(), []
    for rec in _read_history(repo, ticket) + [r for r in journal if _is_transition(r)]:
        if rec.get("ticket") != ticket or _secs(rec.get("timestamp")) is None:
            continue
        key = (rec.get("timestamp"), rec.get("from"), rec.get("to"), rec.get("action"))
        if key in seen:
            continue
        seen.add(key)
        transitions.append(rec)
    if not transitions:
        raise NoTicket(ticket)
    transitions.sort(key=lambda r: _secs(r["timestamp"]))
    tier = next((t.get("tier") for t in reversed(transitions) if t.get("tier")), None)
    start = _secs(transitions[0]["timestamp"])
    last = _secs(transitions[-1]["timestamp"])
    closed = transitions[-1].get("to") == "IDLE"

    # The records of this ticket: tagged with it, or untagged inside its window.
    # Positions in the journal (append-only, so chronological) place the untimed
    # ones; the moment places the timed ones.
    pos = [i for i, r in enumerate(journal) if _is_transition(r) and r.get("ticket") == ticket]
    first_pos, last_pos = (pos[0], pos[-1]) if pos else (None, None)
    if pos and not closed:
        last_pos = len(journal) - 1
    end = last
    if not closed:
        later = [_secs(r.get("at")) for r in journal
                 if not _is_transition(r) and _secs(r.get("at")) is not None
                 and r.get("ticket", ticket) == ticket and r.get("record") != "session"]
        end = max([last] + [s for s in later if s >= start])
    timed, untimed = [], 0
    for i, rec in enumerate(journal):
        if _is_transition(rec) or rec.get("record") == "session":
            continue
        tagged = "ticket" in rec
        if tagged and rec.get("ticket") != ticket:
            continue
        at = _secs(rec.get("at"))
        if at is None:
            inside = tagged or (first_pos is not None and first_pos <= i <= last_pos)
            if inside:
                untimed += 1
            continue
        if tagged or start <= at <= end or rec.get("record") == "turn":
            timed.append(rec)

    # What the tool could measure, from the session records in effect: the last
    # one before the ticket started and every one inside it.
    sessions = [r for r in journal if r.get("record") == "session" and _secs(r.get("at")) is not None]
    before = [s for s in sessions if _secs(s["at"]) <= start]
    in_effect = before[-1:] + [s for s in sessions if start < _secs(s["at"]) <= end]
    not_measured = []
    for m in MEASURES:
        if not in_effect or any(not (s.get("measures") or {}).get(m) for s in in_effect):
            not_measured.append(m)
    models = sorted({str(s.get("model") or "unknown") for s in in_effect})

    # Phases: each transition opens the phase it enters, until the next one.
    spans = []
    for i, t in enumerate(transitions):
        phase = t.get("to")
        t0 = _secs(t["timestamp"])
        t1 = _secs(transitions[i + 1]["timestamp"]) if i + 1 < len(transitions) else end
        if phase == "IDLE":
            continue
        spans.append((phase, t0, max(t0, t1)))
    phases = OrderedDict()
    for phase, _, _ in spans:
        phases.setdefault(phase, {"phase": phase, "wall": 0, "human_wait": 0,
                                  "subagents": OrderedDict(), "retries": 0})
    for phase, t0, t1 in spans:
        phases[phase]["wall"] += t1 - t0

    for rec in timed:
        if rec.get("record") != "turn":
            continue
        a0, a1 = _secs(rec.get("idle_since")), _secs(rec.get("at"))
        if a0 is None or a1 is None or a1 < a0:
            continue
        for phase, t0, t1 in spans:
            phases[phase]["human_wait"] += _overlap(a0, a1, t0, t1)

    def phase_at(s):
        for phase, t0, t1 in spans:
            if t0 <= s < t1 or (t0 == t1 == s):
                return phase
        return spans[-1][0] if spans and s >= spans[-1][1] else None

    open_runs = {}
    runs = []
    calls = []                          # [start record, end record or None]
    for rec in sorted((r for r in timed if r.get("record") == "subagent"),
                      key=lambda r: _secs(r["at"])):
        name = str(rec.get("name") or "unknown")
        if rec.get("event") == "start":
            calls.append([rec, None])
            open_runs.setdefault(name, []).append(calls[-1])
        elif rec.get("event") == "end" and open_runs.get(name):
            call = open_runs[name].pop(0)
            call[1] = rec
            s0 = _secs(call[0]["at"])
            runs.append((name, s0, _secs(rec["at"]) - s0))
    for name, starts in open_runs.items():
        runs += [(name, _secs(call[0]["at"]), None) for call in starts]
    for name, s0, dur in sorted(runs, key=lambda r: r[1]):
        phase = phase_at(s0)
        if phase is None:
            continue
        sub = phases[phase]["subagents"].setdefault(
            name, {"runs": 0, "total": 0, "untimed_runs": 0})
        sub["runs"] += 1
        if dur is None:
            sub["untimed_runs"] += 1
        else:
            sub["total"] += dur

    back = _backward_edges(tier, next((t.get("graph") for t in reversed(transitions)
                                       if t.get("graph")), None))
    backward = 0
    for t in transitions:
        if t.get("from") != t.get("to") and "%s->%s" % (t.get("from"), t.get("to")) in back:
            backward += 1
            if t.get("from") in phases:
                phases[t["from"]]["retries"] += 1
    spent = 0
    for rec in timed:
        if rec.get("record") == "spent" and rec.get("ticket") == ticket:
            spent += 1
            if rec.get("phase") in phases:
                phases[rec["phase"]]["retries"] += 1

    out_phases = []
    for p in phases.values():
        row = {"phase": p["phase"], "wall": p["wall"], "retries": p["retries"]}
        if "human_wait" in not_measured:
            row["human_wait"] = NOT_MEASURED
            row["agent"] = NOT_MEASURED
        else:
            row["human_wait"] = p["human_wait"]
            row["agent"] = p["wall"] - p["human_wait"]
        row["subagents"] = NOT_MEASURED if "subagents" in not_measured else dict(p["subagents"])
        out_phases.append(row)

    totals = {"wall": sum(p["wall"] for p in out_phases),
              "retries": backward + spent, "untimed": untimed}
    for k in ("human_wait", "agent"):
        totals[k] = (NOT_MEASURED if "human_wait" in not_measured
                     else sum(p[k] for p in out_phases))
    roles, not_chosen = models_of(calls, _run_attempts(journal, ticket), in_effect)
    return {"ticket": ticket, "tier": tier, "closed": closed, "phases": out_phases,
            "totals": totals, "retries": {"backward_edges": backward, "spent": spent,
                                          "total": backward + spent},
            "models": NOT_MEASURED if "model" in not_measured else models,
            "not_measured": not_measured, "untimed": untimed,
            "runs": runs_of(journal, ticket), "roles": roles, "not_chosen": not_chosen}


def _run_attempts(journal, ticket):
    """The `attempt` records of scope `run` of the ticket, oldest first."""
    return [r for r in journal if r.get("record") == "attempt" and r.get("scope") == "run"
            and r.get("ticket") in (None, ticket)]


def models_of(calls, attempts, sessions):
    """`(roles, not chosen)` (#115): on which model each role ran, and what ran
    on `inherit` with the reason. From the subagents' records (`calls`, each
    its start and its end) and the headless runs' attempts; a record written
    before they named a model says neither. A tool whose hooks never see a
    subagent (`sessions`, the session records in effect) leaves no record of
    one, so it is named once, with no count."""
    roles, left = OrderedDict(), OrderedDict()

    def took(rec, ran=None, phase=None):
        # A journal is a committed file: a value that is not text says nothing.
        rec = {k: v for k, v in rec.items() if isinstance(v, str)}
        asked, role, size = rec.get("model"), rec.get("role"), rec.get("size")
        if asked is None:
            return
        if role is not None:
            row = roles.setdefault((role, size, asked, ran or asked), {
                "role": role, "size": size, "asked": asked, "model": ran or asked, "runs": 0,
                "escalated": 0})
            row["runs"] += 1
            row["escalated"] += 1 if rec.get("escalated_from") else 0
        if asked == "inherit":
            phase = None if role is not None else phase
            row = left.setdefault((role, phase, rec.get("tool"), size, rec.get("why")), {
                "role": role, "phase": phase, "tool": rec.get("tool"), "size": size, "runs": 0,
                "why": rec.get("why")})
            row["runs"] += 1

    for rec in attempts:
        took(rec, phase=rec.get("phase_before"))
    for start, end in calls:
        if start.get("role") is not None:
            took(start, ran=(end or {}).get("resolved_model"))
    rows = list(left.values())
    for tool in OrderedDict((s.get("tool"), None) for s in sessions
                            if s.get("tool") and not (s.get("measures") or {}).get("subagents")):
        why = _cannot_choose(tool)
        if why:
            rows.append({"role": None, "phase": None, "tool": tool, "size": None, "runs": None,
                         "why": why})
    return list(roles.values()), rows


def _cannot_choose(tool):
    """Why `tool` gives no subagent a model of its own, or None."""
    sys.path.insert(0, _HERE)
    import daw_models
    try:
        return daw_models.cannot_choose(tool)
    except Exception:                                         # noqa: BLE001
        return None


def runs_of(journal, ticket):
    """Each headless run of the ticket (`daw run`, #112), oldest first: the
    `attempt` records of scope `run`, with the phases, outcome, duration and
    model (None when the record names none)."""
    out = []
    for r in _run_attempts(journal, ticket):
        secs = r.get("seconds")
        out.append({"phase_before": r.get("phase_before"), "phase_after": r.get("phase_after"),
                    "outcome": r.get("outcome"), "model": r.get("model"),
                    "block": r.get("block"), "role": r.get("role"),
                    "seconds": secs if isinstance(secs, int) and not isinstance(secs, bool)
                    else None, "at": r.get("at")})
    return out


# ── Printing ─────────────────────────────────────────────────────────────────

def dur(v):
    """7m30s, 1h02m03s, 0s — or the words, for a figure that has none."""
    if not isinstance(v, int):
        return str(v)
    h, rest = divmod(max(0, v), 3600)
    m, s = divmod(rest, 60)
    if h:
        return "%dh%02dm%02ds" % (h, m, s)
    if m:
        return "%dm%02ds" % (m, s)
    return "%ds" % s


def times(n):
    return "%d run%s" % (n, "" if n == 1 else "s")


def render(rep):
    lines = ["daw report %s (%s%s)" % (rep["ticket"], rep["tier"] or "no tier",
                                       "" if rep["closed"] else ", open"), ""]
    row = "%-10s %-12s %-12s %-12s %s"
    lines.append(row % ("phase", "wall", "agent", "human wait", "retries"))
    for p in rep["phases"]:
        lines.append(row % (p["phase"], dur(p["wall"]), dur(p["agent"]),
                            dur(p["human_wait"]), p["retries"]))
        if p["subagents"] == NOT_MEASURED:
            lines.append("  subagents: " + NOT_MEASURED)
        else:
            for name, s in p["subagents"].items():
                extra = (", %d untimed" % s["untimed_runs"]) if s["untimed_runs"] else ""
                lines.append("  subagent %s: %d run%s, %s%s" % (
                    name, s["runs"], "" if s["runs"] == 1 else "s", dur(s["total"]), extra))
    t = rep["totals"]
    lines.append(row % ("total", dur(t["wall"]), dur(t["agent"]), dur(t["human_wait"]),
                        t["retries"]))
    lines.append("")
    r = rep["retries"]
    lines.append("retries: %d (%d backward edge%s, %d spent)" % (
        r["total"], r["backward_edges"], "" if r["backward_edges"] == 1 else "s", r["spent"]))
    lines.append("%d records untimed, left out" % rep["untimed"])
    models = rep["models"]
    lines.append("model: " + (models if isinstance(models, str) else ", ".join(models)))
    if rep.get("runs"):
        lines += ["", "Runs"]
        for n, r in enumerate(rep["runs"], 1):
            lines.append("  %d. %s → %s  %s  %s%s" % (
                n, r.get("phase_before") or "?", r.get("phase_after") or "?",
                r.get("outcome") or "?", dur(r["seconds"]) if r.get("seconds") is not None
                else "untimed", (("  block %s, %s" % (r["block"], r.get("role") or "run"))
                                 if r.get("block") else "")
                + (("  model %s" % r["model"]) if r.get("model") else "")))
    if rep.get("parked"):
        detail = rep["parked"].get("detail")
        lines.append("parked: %s%s" % (rep["parked"].get("reason"),
                                       (" — " + str(detail)[:300]) if detail else ""))
    if rep.get("roles"):
        lines += ["", "Models"]
        for r in rep["roles"]:
            lines.append("  %s: %s → %s%s, %s%s" % (
                r["role"], r["size"] or "no size", r["model"],
                "" if r["model"] == r["asked"] else " (asked: %s)" % r["asked"], times(r["runs"]),
                (", %d escalated" % r["escalated"]) if r["escalated"] else ""))
    if rep.get("not_chosen"):
        lines += ["", "Not chosen"]
        for r in rep["not_chosen"]:
            who = r["role"] or ("the run of %s" % r["phase"] if r["phase"]
                                else "subagents on %s" % r["tool"])
            lines.append("  - %s: %s%s" % (who, r["why"] or "no reason recorded",
                                           "" if r["runs"] is None else ", %s" % times(r["runs"])))
    if rep["not_measured"]:
        lines += ["", "Not measured on this tool"]
        lines += ["  - " + WHY[m] for m in rep["not_measured"]]
    return "\n".join(lines)


def report(repo, ticket, as_json):
    repo = os.path.abspath(repo)
    try:
        rep = build(repo, ticket)
    except NoTicket:
        print("daw report: no ticket %s in %s" % (ticket, _state_file(repo, ticket)),
              file=sys.stderr)
        return 2
    rep["parked"] = parked(repo, ticket)
    sys.path.insert(0, _HERE)
    import daw_worker
    print(daw_worker.scrub(json.dumps(rep, indent=2) if as_json else render(rep)))
    return 0


def parked(repo, ticket):
    """Why the ticket waits (#109), from `daw_park.parked_of`, the one reader;
    None when it does not, or when this checkout has no state of it."""
    sys.path.insert(0, _HERE)
    import daw_park
    try:
        return daw_park.parked_of(repo, ticket)
    except Exception:                                         # noqa: BLE001
        return None


def lease(args):
    """`daw take` and `daw release`: the rules are `daw_lease`'s."""
    sys.path.insert(0, _HERE)
    import daw_lease
    import daw_state
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        if args.cmd == "take":
            said = daw_lease.take(root, args.ticket, args.session, orphan=args.orphan)
        else:
            said = daw_lease.release(root, args.ticket, session=args.session)
    except daw_lease.Refused as why:
        print("daw %s: %s" % (args.cmd, why), file=sys.stderr)
        return 2
    except Exception as exc:                  # noqa: BLE001 — a sentence, never a stack
        print("daw %s: could not finish (%s: %s); check the ticket's state on origin before "
              "going on." % (args.cmd, type(exc).__name__, exc), file=sys.stderr)
        return 2
    print(said)
    return 0


def running(args):
    """`daw run`: the rules are `daw_run`'s (#112)."""
    sys.path.insert(0, _HERE)
    import daw_run
    import daw_state
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        said = daw_run.run(root, args.ticket, tool=args.tool, until=args.until)
    except daw_run.Refused as why:
        print("daw run: %s" % why, file=sys.stderr)
        return 2
    except daw_run.NotParked as why:
        print("daw run: %s" % why, file=sys.stderr)
        return 1
    except Exception as exc:                  # noqa: BLE001 — a sentence, never a stack
        print("daw run: could not finish (%s: %s); check the ticket's state on origin before "
              "going on." % (type(exc).__name__, exc), file=sys.stderr)
        return 2
    print(said)
    return 0


def blocks(args):
    """`daw blocks`: the rules are `daw_blocks`'s (#118)."""
    sys.path.insert(0, _HERE)
    import daw_blocks
    import daw_run
    import daw_state
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        how, said = daw_blocks.for_session(root, args.ticket, args.session, tool=args.tool,
                                           say=lambda line: print("daw blocks: " + line,
                                                                  file=sys.stderr))
    except daw_blocks.Refused as why:
        print("daw blocks: %s" % why, file=sys.stderr)
        return 2
    except daw_run.NotParked as why:
        print("daw blocks: %s" % why, file=sys.stderr)
        return 1
    except Exception as exc:                  # noqa: BLE001 — a sentence, never a stack
        print("daw blocks: could not finish (%s: %s); run it again to go on from what is "
              "integrated." % (type(exc).__name__, exc), file=sys.stderr)
        return 2
    if how is None:
        print("Implement the blocks of %s one by one, in this session: %s." % (args.ticket, said))
        return 3
    print(said)
    return 0 if how == "done" else 1


def parking(args):
    """`daw park` and `daw unpark`: the rules are `daw_park`'s (#109)."""
    sys.path.insert(0, _HERE)
    import daw_park
    import daw_state
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        if args.cmd == "park":
            if args.go_back:
                said = daw_park.park_go_back(root, args.ticket)
            elif args.approval:
                said = daw_park.park_approval(root, args.ticket, args.approval)
            else:
                question = daw_park._clean(args.question)
                if not question:
                    raise daw_park.Refused("--question takes the question, in words")
                said = daw_park.park(root, args.ticket, "question", question)
        else:
            said = daw_park.unpark(root, args.ticket, answer=args.answer, approve=args.approve)
    except daw_park.Refused as why:
        print("daw %s: %s" % (args.cmd, why), file=sys.stderr)
        return 2
    except Exception as exc:                  # noqa: BLE001 — a sentence, never a stack
        print("daw %s: could not finish (%s: %s); check the ticket's state on origin before "
              "going on." % (args.cmd, type(exc).__name__, exc), file=sys.stderr)
        return 2
    print(said)
    return 0


def specs(args):
    """`daw specs apply`: the rules are `daw_specs`'s (#208). It holds the lock a
    transition holds, so the two cannot write the same ticket at once."""
    sys.path.insert(0, _HERE)
    import daw_specs
    import daw_state
    import transition
    root = os.path.abspath(args.repo) if args.repo != "." else (
        daw_state.find_root() or os.path.abspath("."))
    try:
        ticket = daw_state.branch_ticket(root)
        if ticket:
            transition._take_state_lock(daw_state.ticket_path(root, ticket),
                                        transition._load_validator())
        done = daw_specs.apply_again(root)
    except (daw_specs.SpecsRefused, daw_specs.SpecsUnknown) as why:
        print("daw specs apply: nothing was written: %s" % daw_specs.shown(str(why)),
              file=sys.stderr)
        return 2
    except Exception as exc:                  # noqa: BLE001 — a sentence, never a stack
        print("daw specs apply: could not finish (%s: %s); look at `git status` before going on."
              % (type(exc).__name__, daw_specs.shown(str(exc))), file=sys.stderr)
        return 2
    for said in done["said"]:
        print("daw specs apply: %s." % daw_specs.shown(said), file=sys.stderr)
    for rel in done["written"]:
        print("staged %s" % rel)
    if done["base"] and not done["written"]:
        print("The descriptions of %s are already what they should be over %s."
              % (done["ticket"], done["base"][:12]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="daw")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("report", help="where a ticket's time went")
    p1.add_argument("ticket")
    p1.add_argument("--json", action="store_true")
    p1.add_argument("--repo", default=".")
    config = sub.add_parser("config", help="DAW's settings, .daw/config.yml at every level")
    what = config.add_subparsers(dest="action", required=True)
    show = what.add_parser("show", help="the effective settings and the level that set each")
    show.add_argument("--json", action="store_true", help="print them as JSON")
    show.add_argument("--repo", default=".", help="the repository (default: .)")
    show.add_argument("--workspace", default=None,
                      help="the workspace whose .daw/config.yml is the organization level")
    test = sub.add_parser("test", help="run a block's tests: red before its code, green after")
    test.add_argument("kind", choices=("red", "green"))
    test.add_argument("block", type=int)
    test.add_argument("--repo", default=".", help="the repository (default: .)")
    take = sub.add_parser("take", help="make a ticket this session's, on origin (#104)")
    take.add_argument("ticket")
    take.add_argument("--session", required=True,
                      help="this session's id, as the session start printed it")
    take.add_argument("--orphan", action="store_true",
                      help="take over a ticket whose owner is orphaned: its worktree's "
                           "leftovers are committed as a checkpoint and the attempt recorded")
    take.add_argument("--repo", default=".")
    release = sub.add_parser("release", help="clear a ticket's owner on origin (#104)")
    release.add_argument("ticket")
    release.add_argument("--session", required=True,
                         help="this session's id: a ticket another session owns is refused")
    release.add_argument("--repo", default=".")
    runp = sub.add_parser("run", help="take a ticket, run its phases headless, release it (#112)")
    runp.add_argument("ticket")
    runp.add_argument("--tool", default=None,
                      help="the adapter to start (default: run.tool, one of run.tools)")
    runp.add_argument("--until", default=None, metavar="PHASE",
                      help="stop once the ticket reaches this phase")
    runp.add_argument("--repo", default=".")
    blk = sub.add_parser("blocks", help="implement the spec's blocks, several at once (#118)")
    blk.add_argument("ticket")
    blk.add_argument("--session", required=True,
                     help="this session's id, as the session start printed it")
    blk.add_argument("--tool", default=None,
                     help="the adapter to start (default: run.tool, one of run.tools)")
    blk.add_argument("--repo", default=".")
    check = sub.add_parser("verify", help="the pull request check: recompute the ticket's proof")
    check.add_argument("--branch", default=None,
                       help="the pull request's branch (default: the current branch); CI "
                            "passes it, because its checkout is detached")
    check.add_argument("--repo", default=".", help="the repository (default: .)")
    check.add_argument("--json", action="store_true", help="print the checks as JSON")
    check.add_argument("--today", default=None, help=argparse.SUPPRESS)
    new = sub.add_parser("new", help="allocate a ticket's ID and push its record")
    new.add_argument("--type", "--tier", dest="tier", default=None,
                     help="FEAT, BUG, DOC or TASK (FREE takes no ID; to think about something "
                          "rather than change it, /daw-explore); with --issue it may be left out, "
                          "and the issue's own type is taken; --tier is the same flag")
    new.add_argument("--title", required=True, help="the ticket's one-line name")
    new.add_argument("--issue", default=None,
                     help="the number of an issue already opened: its record is written "
                          "without opening another, with the issue's type; a --type that "
                          "contradicts it is refused")
    new.add_argument("--notes", default=None,
                     help="a file of notes (from /daw-explore), inside this checkout, written "
                          "beside the record, in its own commit")
    new.add_argument("--autonomy", default=None, choices=("step-by-step", "autopilot"),
                     help="the person's choice of autonomy, recorded for CLASSIFY (#112)")
    new.add_argument("--repo", default=".", help="the repository (default: .)")
    listing = sub.add_parser("list", help="every ticket of the workspace, one row per part, "
                                          "read from origin (#108)")
    listing.add_argument("--mine", action="store_true",
                         help="only the rows whose owner's email is `git config user.email`")
    listing.add_argument("--owner", default=None,
                         help="only the rows whose owner's whole name, email or the email's "
                              "part before the @ is this, ignoring case")
    listing.add_argument("--phase", default=None, help="only the rows at this phase")
    listing.add_argument("--status", default=None, help="only the parts with this status")
    listing.add_argument("--tier", default=None, help="only the tickets of this tier")
    listing.add_argument("--blocked", action="store_true",
                         help="only the tickets that wait on another, or whose wait cannot be "
                              "judged (#154)")
    listing.add_argument("--blocked-by", default=None, metavar="TICKET",
                         help="only the tickets that still wait on this one")
    listing.add_argument("--json", action="store_true", help="print the rows as JSON")
    listing.add_argument("--repos", default=None, metavar="A,B,C",
                         help="the same view over these standalone repositories' own "
                              "registries: local clones, by path or by a name next to this "
                              "one; it writes nothing")
    listing.add_argument("--repo", default=".", help="the repository (default: .)")
    notes = sub.add_parser("notes", help="print a ticket's notes from /daw-explore, fetched "
                                         "from the registry (#160)")
    notes.add_argument("ticket", help="the ticket's ID, or a part's (FEAT-009a)")
    notes.add_argument("--repo", default=".", help="the repository (default: .)")
    spl = sub.add_parser("split", help="write a ticket's parts into its record, from a plan (#156)")
    spl.add_argument("ticket")
    spl.add_argument("--from", dest="plan", default=None, metavar="PLAN",
                     help="the plan, a JSON file inside this checkout (.daw-work/plan.json)")
    spl.add_argument("--check", action="store_true",
                     help="run every check, print the split and write nothing")
    spl.add_argument("--keep", default=None, metavar="WHY",
                     help="instead of --from: why a person keeps the ticket whole over a limit")
    # Taken only to be refused, naming `--from`.
    spl.add_argument("--part", action="append", default=None, help=argparse.SUPPRESS)
    spl.add_argument("--root", default=".", help="the repository (default: .)")
    prt = sub.add_parser("part", help="set the status of one part of a split ticket")
    prt.add_argument("ticket")
    prt.add_argument("part_repo", metavar="part",
                     help="the part's letter, or its slug in a record split by repository")
    prt.add_argument("--status", required=True,
                     help="pending, active, done (once the forge confirms the merge) or "
                          "\"dropped: <why>\"")
    prt.add_argument("--give", action="append", default=None, metavar="AC-NN=PART",
                     help="with \"dropped: <why>\": the open part that takes this criterion, once "
                          "for each")
    prt.add_argument("--drop", action="append", default=None, metavar="AC-NN=REASON",
                     help="with \"dropped: <why>\": why nobody takes this criterion, a person's "
                          "to say, once for each")
    prt.add_argument("--reason", default=None,
                     help="with --give: why the part that takes them goes over split.criteria")
    prt.add_argument("--root", default=".", help="the repository (default: .)")
    con = sub.add_parser("contract", help="correct what the parts of a split ticket share, for "
                                          "every part at once (#156)")
    con.add_argument("ticket")
    con.add_argument("name", help="the contract, by the name the record has")
    con.add_argument("--shape", default=None, help="its shape from now on")
    con.add_argument("--owner", default=None, metavar="PART", help="the open part that owns it now")
    con.add_argument("--test", default=None, metavar="PATH::NAME", help="the test that holds it now")
    con.add_argument("--reason", default=None, help="why, written in the record")
    con.add_argument("--root", default=".", help="the repository (default: .)")
    whl = sub.add_parser("whole", help="run the test of each criterion of a split ticket with its "
                                       "parts together: close it when all are met, and open one "
                                       "more part for what is not (#157)")
    whl.add_argument("ticket")
    whl.add_argument("--close", action="store_true",
                     help="run no test: close it from the results recorded, or say what is missing")
    whl.add_argument("--root", default=".", help="the repository (default: .)")
    park = sub.add_parser("park", help="record why a ticket waits on a person (#109)")
    park.add_argument("ticket")
    why = park.add_mutually_exclusive_group(required=True)
    why.add_argument("--question", default=None,
                     help="the question a person must answer before the ticket goes on")
    why.add_argument("--approval", default=None, choices=("arrow", "commit", "merge"),
                     help="ask a person to approve the next arrow, the commit or the merge (#112)")
    why.add_argument("--go-back", action="store_true",
                     help="the go-back proposal in .daw-work/goback-proposal.txt waits on "
                          "its approval")
    park.add_argument("--repo", default=".")
    unpark = sub.add_parser("unpark", help="answer a parked ticket and clear it (#109)")
    unpark.add_argument("ticket")
    how = unpark.add_mutually_exclusive_group(required=True)
    how.add_argument("--answer", default=None, help="the answer, journaled for the next run")
    how.add_argument("--approve", action="store_true",
                     help="approve the parked go-back, arrow, commit or merge")
    unpark.add_argument("--repo", default=".")
    for name, does in (("block", "write that a ticket waits on another (#154)"),
                       ("unblock", "take a ticket's wait on another out (#154)")):
        link = sub.add_parser(name, help=does)
        link.add_argument("ticket")
        link.add_argument("--by", required=True, metavar="TICKET",
                          help="the ticket it waits on")
        link.add_argument("--repo", default=".", help="the repository (default: .)")
    explore = sub.add_parser("explore", help="the rules of /daw-explore: propose tickets, "
                                             "approve some or none (#160)")
    explore.add_argument("--repo", default=".", help="the repository (default: .)")
    steps = explore.add_subparsers(dest="action")
    step = steps.add_parser("propose", help="check the proposed tickets and keep them")
    step.add_argument("--file", required=True, help="the proposal, as JSON")
    step.add_argument("--repo", default=argparse.SUPPRESS, help="the repository (default: .)")
    step = steps.add_parser("approve", help="create only the numbered tickets (none: nothing)")
    step.add_argument("numbers", nargs="*", type=int)
    step.add_argument("--repo", default=argparse.SUPPRESS, help="the repository (default: .)")
    step = steps.add_parser("end", help="clear the proposal and create nothing")
    step.add_argument("--repo", default=argparse.SUPPRESS, help="the repository (default: .)")
    specsp = sub.add_parser("specs", help="the descriptions of openspec/specs/ (#208)")
    again = specsp.add_subparsers(dest="action", required=True).add_parser(
        "apply", help="write the ticket's descriptions again, over what the default branch has")
    again.add_argument("--repo", default=".", help="the repository (default: .)")
    owes = sub.add_parser("steps", help="the steps a ticket owes, or a change, by its type and its "
                                        "paths (#258, #260)")
    owes.add_argument("ticket", nargs="?", default=None, metavar="ID",
                      help="a ticket, whose state says its type, its files and its steps")
    owes.add_argument("--type", default=None, metavar="TYPE",
                      help="FEAT, BUG, DOC or TASK")
    owes.add_argument("--file", action="append", default=[], metavar="PATH",
                      help="a file the change touches, from the repository's root; once per file")
    owes.add_argument("--owe", action="append", default=[], metavar="STEP",
                      help="a step to add, by the name this command prints; once per step")
    owes.add_argument("--repo", default=".", help="the repository (default: .)")
    args = ap.parse_args(argv)
    if args.cmd in ("take", "release", "park", "unpark", "run", "blocks"):
        sys.path.insert(0, _HERE)
        import daw_state  # same directory
        refusal = daw_state.run_block_reason("`daw %s`" % args.cmd)
        if refusal:
            print("daw %s: %s" % (args.cmd, refusal), file=sys.stderr)
            return 2
    if args.cmd == "specs":
        return specs(args)
    if args.cmd == "steps":
        sys.path.insert(0, _HERE)
        import daw_steps  # same directory
        if args.ticket is None and args.type is None:
            owes.error("say a ticket's ID, or a change's --type")
        if args.ticket is not None and (args.type is not None or args.file or args.owe):
            owes.error("an ID goes alone: the ticket's state says its type, its files and its steps")
        try:
            daw_steps.known(args.type or daw_steps.TYPES[0], args.owe)
        except ValueError as why:
            owes.error(str(why))
        return daw_steps.main(args)
    if args.cmd == "list":
        sys.path.insert(0, _HERE)
        import daw_list  # same directory
        return daw_list.main(args)
    if args.cmd == "explore":
        sys.path.insert(0, _HERE)
        import daw_explore  # same directory
        return daw_explore.main(args)
    if args.cmd in ("park", "unpark"):
        return parking(args)
    if args.cmd in ("block", "unblock"):
        sys.path.insert(0, _HERE)
        import daw_blockers  # same directory
        return daw_blockers.main(args.cmd, args.repo, args.ticket, args.by)
    if args.cmd in ("take", "release"):
        return lease(args)
    if args.cmd == "run":
        return running(args)
    if args.cmd == "blocks":
        return blocks(args)
    if args.cmd == "verify":
        sys.path.insert(0, _HERE)
        import daw_verify  # same directory
        return daw_verify.main(args)
    if args.cmd == "report":
        return report(args.repo, args.ticket, args.json)
    if args.cmd == "new":
        sys.path.insert(0, _HERE)
        import daw_tickets  # same directory
        return daw_tickets.main_new(args.repo, args.tier, args.title, args.issue,
                                    notes_file=args.notes, autonomy=args.autonomy)
    if args.cmd == "notes":
        sys.path.insert(0, _HERE)
        import daw_tickets  # same directory
        if daw_tickets.PART_ID.match(args.ticket):
            import daw_split  # same directory
            return daw_split.main_notes(args.repo, args.ticket)
        return daw_tickets.main_notes(args.repo, args.ticket)
    if args.cmd == "split":
        sys.path.insert(0, _HERE)
        import daw_split  # same directory
        return daw_split.main_split(args.root, args.ticket, args.plan, args.check, args.part,
                                    args.keep)
    if args.cmd == "part":
        sys.path.insert(0, _HERE)
        import daw_split  # same directory
        return daw_split.main_part(args.root, args.ticket, args.part_repo, args.status,
                                   args.give, args.drop, args.reason)
    if args.cmd == "contract":
        sys.path.insert(0, _HERE)
        import daw_split  # same directory
        return daw_split.main_contract(
            args.root, args.ticket, args.name,
            {"shape": args.shape, "owner": args.owner, "test": args.test}, args.reason)
    if args.cmd == "whole":
        sys.path.insert(0, _HERE)
        import daw_whole  # same directory
        return daw_whole.main_whole(args.root, args.ticket, close=args.close)
    sys.path.insert(0, _HERE)
    if args.cmd == "test":
        import daw_tests  # same directory
        return daw_tests.main_test(args.kind, args.block, args.repo)
    sys.path.insert(0, _HERE)
    import daw_config  # same directory
    return daw_config.show(args.repo, args.json, args.workspace)


if __name__ == "__main__":
    sys.exit(ask.answered("daw", main))
