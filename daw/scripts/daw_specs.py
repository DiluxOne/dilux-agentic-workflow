#!/usr/bin/env python3
"""The step that keeps `openspec/specs/` true: a ticket's change, applied (#207).

A ticket's OpenSpec change says what it alters; `openspec/specs/<capability>/
spec.md` says what the product does today. The ticket's own commit has to carry
both, so `transition.py --write` runs this on the edge into CLOSEOUT of a ticket
whose state has `specs: "daw"`: it applies the change to the descriptions,
archives it and leaves a receipt, and nobody runs `openspec archive`. A FIX or a
QUICK-FIX whose approved document says `**Described behaviour:** unchanged — <why>`
has no change (#211): the descriptions stay as they are and the receipt keeps why.

- `apply_change(before, change)` is pure: the descriptions after the change.
- `base_descriptions(root, ticket, base)` reads the descriptions at a commit and
  applies to them the changes of the tickets this branch is stacked on.
- `compute(root, ticket, base)` applies the ticket's own change to those. It
  never reads `openspec/specs/` from disk.
- `described(root, ticket, tier)` is what a FIX or a QUICK-FIX says it does to
  them, and `try_change(root, ticket)` is F-PRD-13's trial in DEFINE.
- `run_step`, `revert_step` and `apply_again` are the only writers. Every check
  comes before the first write, a run cut halfway is finished by the next one,
  and what a run that fails did is undone. `apply_again` is `daw specs apply`
  (#208): the branch took the default branch, so the change is applied again
  over what is there now.
- `verify_findings(root, ticket, state)` is what `daw verify` asks of it all
  (V7, #209): the receipt, the archived change and the descriptions, recomputed
  from git, and the tests they name (#212). It writes nothing.

The numbers of a ticket (`FR-01`, `AC-02`) start again in the next one, so
nothing here is matched by them or written with them: a requirement is its name.

No CLI: this module is imported, the way `daw_change` and `daw_receipt` are.
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import unicodedata

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

import daw_change  # noqa: E402 — the one parser, and the one answer to "where is it"
import daw_coverage  # noqa: E402 — the one merge base with the default branch
import daw_receipt  # noqa: E402 — what a change's seal covers, and the one clock
import daw_state  # noqa: E402 — where the ticket's folder is
import daw_steps  # noqa: E402 — what a ticket owes by the files it names
import daw_tests  # noqa: E402 — a JSON receipt witnessed by its sha256
import daw_worker  # noqa: E402 — what of a worker is never printed

DAW = "daw"                            # the one value of the state's `specs`
SPECS = "openspec/specs"
RECEIPT = "specs-applied.json"
FIXES = ("FIX", "QUICK-FIX")           # the tiers that may leave them as they are
APPROVED = "specs-approved"            # the journal's record of what was approved
COMMAND = "python3 .daw/scripts/daw.py specs apply"
_DESCRIPTION = re.compile(r"^openspec/specs/(.+)/spec\.md$")
_ARCHIVED = re.compile(r"^openspec/changes/archive/\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_LITERAL = "--literal-pathspecs"       # a folder named `a*` is that folder


_UNKNOWN = ("what the change of ticket %s was approved against is not recorded, so a requirement "
            "another ticket changed since would not be noticed")


class SpecsRefused(ValueError):
    """The change does not apply, or applying it would lose something."""


class SpecsConflict(SpecsRefused):
    """Requirements that are not what a ticket's change was approved against.

    `conflicts` has one `{ticket, capability, requirement, now, ours}` for each:
    the text there now, None when it is not there any more, and what the ticket
    says of it. As text it shows both versions of each, and how to go on."""

    how = ("Run `git merge --abort` if a merge is open, go back to DEFINE, take the default branch "
           "there, write the requirement over the text that is there now, and approve it again. "
           "Never settle a description by hand")

    def __init__(self, conflicts):
        super().__init__(conflicts)
        self.conflicts = conflicts

    def __str__(self):
        out = ["the change was approved over another text of %s:" % (
            "this requirement" if len(self.conflicts) == 1 else "these requirements")]
        for c in self.conflicts:
            out += ["", "capability `%s`, requirement `%s`" % (c["capability"], c["requirement"]),
                    "--- there now", c["now"] or "(not there any more)",
                    "--- ticket %s" % c["ticket"], c["ours"]]
        return shown("\n".join(out + ["", self.how]))


class SpecsUnknown(ValueError):
    """No verdict: git or the disk could not answer, and this says why."""


def applies(state):
    """Is the step this ticket's? One classified with `specs: "daw"`."""
    return isinstance(state, dict) and state.get("specs") == DAW


def ticket_state(root, ticket):
    """The state in the ticket's folder, as `carried` reads it. None when it
    has no state here; SpecsUnknown when nobody can read it."""
    path = daw_state.ticket_path(root, ticket)
    if not os.path.lexists(path):
        return None
    state = daw_state._read_json(path) or {}
    if state.get("phase", "?") == "?":
        raise SpecsUnknown("the state of ticket %s cannot be read" % ticket)
    state = carried(state)
    if state.get("specs") not in (None, DAW):
        raise SpecsUnknown("the state of ticket %s says `specs: %r`, which DAW never writes"
                           % (ticket, state["specs"]))
    return state


def ticket_of(root, change):
    """The ticket with a folder here whose change this is, or None."""
    return _ticket_named(_ticket_folders(root), change.rsplit("/", 1)[-1])


# ── What a FIX does to what is described (#211) ──────────────────────────────

def is_fix(tier):
    """May a ticket of `tier` leave what is described as it is? A BUG is judged
    as a FIX (#259)."""
    return daw_receipt.rules_tier(tier) in FIXES


def approved_document(ticket, tier):
    """The document DEFINE approves for a FIX or a QUICK-FIX, repo-relative."""
    return ("docs/daw/specs/rca-%s.md" if daw_receipt.rules_tier(tier) == "FIX"
            else "docs/daw/prd/fix-%s.md") % ticket


def described(root, ticket, tier, text=None):
    """What a FIX or a QUICK-FIX says it does to what is described: `(why it
    stays as it is, None)`, or `(None, its change)`. `text` is its approved
    document, read from the disk when it is not given. The one answer: F-PRD-14,
    the step into CLOSEOUT and the check of its receipt ask here.

    Raises SpecsRefused for a FIX with both or neither, for a QUICK-FIX with a
    change or no line, and for what cannot be read as either."""
    doc, tier = approved_document(ticket, tier), daw_receipt.rules_tier(tier)
    if text is None:
        try:
            with open(_full(root, doc), encoding="utf-8") as fh:
                text = fh.read()
        except (OSError, UnicodeDecodeError) as exc:
            raise SpecsRefused("%s, which says what the ticket does to what is described, cannot "
                               "be read (%s)" % (doc, type(exc).__name__))
    said = doc
    try:
        change = daw_change.find_change(root, ticket)
        reason = daw_change.unchanged_reason(text)
        if change is not None and reason is None and tier == "FIX":
            said = change + "/proposal.md"
            held = dict(daw_receipt.change_files(root, change))
            if said not in held:
                raise SpecsRefused("%s has no proposal.md" % change)
            reason = daw_change.unchanged_reason(held[said])
    except daw_receipt.SealError as why:
        raise SpecsRefused(str(why))
    except daw_change.ChangeError as why:
        raise SpecsRefused(shown("%s: %s" % (said, why)))
    if change is not None and tier != "FIX":
        raise SpecsRefused("ticket %s is a QUICK-FIX and has the change %s: a fix that alters what "
                           "is described is a BUG. Remove the change, or abandon the ticket and "
                           "classify it as a BUG" % (ticket, change))
    if change is not None and reason is not None:
        raise SpecsRefused("%s says the behaviour described is unchanged, and the ticket has the "
                           "change %s, which alters it. Keep one of the two" % (said, change))
    if change is None and reason is None:
        raise SpecsRefused("%s does not say what the fix does to what is described. When it "
                           "restores it, write the line `%s`%s" % (
                               doc, daw_change.DESCRIBED_LINE,
                               "; when it alters it, write its OpenSpec change `openspec/changes/"
                               "%s-<name>/` in DEFINE" % ticket.lower() if tier == "FIX" else ""))
    return reason, change


def owes_no_change(root, ticket, state, commits=False):
    """Why a ticket opened with a type leaves what is described as it is (#260):
    it has no change, and by the files it names and the ones it changed it owes
    neither one nor a cause, so no document of its own says why. None for any
    other ticket. `commits` is `daw_steps.of_ticket`'s."""
    if daw_steps.carried(state).get("graph") is None or _change_named(root, ticket) is not None:
        return None
    passed = daw_steps.passed(state["tier"], ["define"],
                              daw_steps.of_ticket(root, state, commits))
    return passed[0]["reason"] if passed else None


def may_leave(root, ticket, state, commits=False):
    """May the ticket leave what is described as it is, when it has no change?"""
    return is_fix(state.get("tier")) or owes_no_change(root, ticket, state, commits) is not None


def _left_as_is(root, ticket, state, commits=False):
    """`(why the ticket leaves the descriptions as they are, None)`, or `(None,
    its change)`, for one that may leave them: `described` for a fix."""
    reason = owes_no_change(root, ticket, state, commits)
    return (reason, None) if reason else described(root, ticket, state["tier"])


def unchanged_said(root, ticket):
    """Why the ticket left the descriptions as they are, as its receipt says it,
    safe to print; None when it changed them, or no such receipt is witnessed."""
    body = daw_tests.read_named(root, ticket, RECEIPT)
    if body is None or _malformed(body) or body["change"] is not None:
        return None
    return shown(body["unchanged"] or "") or None


# ── Applying a change to the descriptions ────────────────────────────────────

def description_path(capability):
    return "%s/%s/spec.md" % (SPECS, capability)


def _trimmed(lines):
    """The lines without the blank ones at the end."""
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    return lines[:end]


def _scenarios_named(lines):
    """A requirement's lines with every scenario heading written without its
    number. One that was only a number is named by its place."""
    out, count = [], 0
    for line, (kind, head) in zip(lines, daw_change.headings(lines)):
        if kind == "scenario":
            count += 1
            line = "#### Scenario: %s" % (daw_change.bare(head) or "Scenario %d" % count)
        out.append(line)
    return out


class _Description:
    """A capability's text as blocks: requirements by name, and what is not one."""

    def __init__(self, capability, text):
        self.capability = capability
        self.blocks = [[None, []]]          # [requirement's name or None, its lines]
        lines = text.split("\n")
        for line, (kind, head) in zip(lines, daw_change.headings(lines)):
            if kind == "requirement":
                name = daw_change.bare(head)
                if not name:
                    raise _refused(capability, head, "it has only a number for a name in "
                                   + description_path(capability))
                if self.find(name) is not None:
                    raise _refused(capability, name, "%s has two requirements with that name"
                                   % description_path(capability))
                self.blocks.append([name, ["### Requirement: " + name]])
            elif kind == "heading":
                self.blocks.append([None, [line]])
            else:
                self.blocks[-1][1].append(line)
        for block in self.blocks:
            if block[0] is not None:
                block[1] = _scenarios_named(block[1])

    def find(self, name):
        return next((i for i, b in enumerate(self.blocks) if b[0] == name), None)

    def rename(self, old, new):
        block = self.blocks[self.find(old)]
        block[0], block[1][0] = new, "### Requirement: " + new

    def remove(self, name):
        del self.blocks[self.find(name)]

    def modify(self, name, body):
        block = self.blocks[self.find(name)]
        after = block[1][len(_trimmed(block[1])):]
        block[1] = _requirement(name, body) + after

    def add(self, name, body):
        """After the last requirement; with none, under `## Requirements`."""
        at = next((i for i in reversed(range(len(self.blocks)))
                   if self.blocks[i][0] is not None), None)
        if at is None:
            at = next((i for i, b in enumerate(self.blocks)
                       if b[1] and re.match(r"##[ \t]+Requirements\b", b[1][0], re.I)), None)
        if at is None:
            self.blocks.append([None, ["## Requirements"]])
            at = len(self.blocks) - 1
            self._spaced(at - 1)
        self._spaced(at)
        self.blocks.insert(at + 1, [name, _requirement(name, body) + [""]])

    def _spaced(self, i):
        lines = _trimmed(self.blocks[i][1])
        self.blocks[i][1] = lines + [""] if lines else []

    def text(self):
        """The description, or None when no requirement is left in it."""
        if not any(name is not None for name, _ in self.blocks):
            return None
        return "\n".join(ln for _, lines in self.blocks for ln in lines).rstrip("\n") + "\n"


def _requirement(name, body):
    return ["### Requirement: " + name] + _scenarios_named(_trimmed(body))


def _refused(capability, requirement, why):
    return SpecsRefused("capability `%s`, requirement `%s`: %s" % (capability, requirement, why))


def _new_description(capability, change, purpose):
    purpose = purpose or ("What the capability `%s` does today, as first described by the "
                          "OpenSpec change `%s`." % (capability, change.rsplit("/", 1)[-1]))
    return "# %s Specification\n\n## Purpose\n%s\n\n## Requirements\n" % (capability, purpose)


def _name_of(capability, header):
    name = daw_change.bare(header)
    if not name:
        raise _refused(capability, header, "it has only a number for a name, and the number is "
                       "this ticket's alone: give it a name")
    return name


def _apply_one(capability, text, change):
    """One capability's description after its delta, or None when it has none."""
    if not capability:
        raise SpecsRefused("%s has a `specs/spec.md` under no capability: put it in "
                           "`specs/<capability>/spec.md`" % change["change"])
    renames = [r for r in change["renames"] if r["capability"] == capability]
    ops = {}
    for req in change["requirements"]:
        if req["capability"] == capability:
            ops.setdefault(req["delta"], []).append(
                (_name_of(capability, req["header"]), req["body"]))
    if not renames and not ops:
        raise SpecsRefused("capability `%s`: its spec.md in %s holds no requirement, so there is "
                           "nothing to apply" % (capability, change["change"]))
    if ops.get("RENAMED"):
        raise _refused(capability, ops["RENAMED"][0][0], "a RENAMED section takes `- FROM:` and "
                       "`- TO:` pairs, not a requirement: a new text goes under MODIFIED")
    if text is None or not text.strip():
        if renames or set(ops) != {"ADDED"}:
            name = (ops.get("REMOVED") or ops.get("MODIFIED") or [(None, None)])[0][0] or next(
                (r["from"] or r["to"] for r in renames), None) or ""
            raise _refused(capability, name, "the capability has no description yet (%s), so "
                           "there is nothing to rename, remove or modify"
                           % description_path(capability))
        text = _new_description(capability, change["change"], change["purposes"].get(capability))
    doc = _Description(capability, text)

    def known(name, what):
        if doc.find(name) is None:
            raise _refused(capability, name, "%s names a requirement %s does not have. Name it "
                           "exactly as it is there" % (what, description_path(capability)))

    def free(name, what):
        if doc.find(name) is not None:
            raise _refused(capability, name, "%s names a requirement %s already has"
                           % (what, description_path(capability)))

    for pair in renames:
        if not pair["from"] or not pair["to"]:
            raise _refused(capability, pair["from"] or pair["to"] or "RENAMED",
                           "a RENAMED section needs a `- FROM:` and a `- TO:` for each one")
        old, new = _name_of(capability, pair["from"]), _name_of(capability, pair["to"])
        known(old, "RENAMED")
        free(new, "RENAMED")
        doc.rename(old, new)
    for name, _ in ops.get("REMOVED", ()):
        known(name, "REMOVED")
        doc.remove(name)
    modified = set()
    for name, body in ops.get("MODIFIED", ()):
        known(name, "MODIFIED")
        if name in modified:
            raise _refused(capability, name, "the change modifies it twice")
        modified.add(name)
        doc.modify(name, body)
    for name, body in ops.get("ADDED", ()):
        free(name, "ADDED")
        doc.add(name, body)
    return doc.text()


def apply_change(before, change):
    """The descriptions after a change, `{capability: text or None}`. Pure.

    `before` has the same shape, None for a capability with no description;
    `change` is what `daw_change.parse_change` returns. RENAMED first, then
    REMOVED, MODIFIED and ADDED, each matched by its exact name with the
    number off on both sides. Every requirement and scenario heading of a
    capability the change touches is written without its number, and the rest
    is kept as it was. Raises SpecsRefused, naming the capability and the
    requirement, when any of it does not apply.
    """
    after = dict(before)
    for capability in change["capabilities"]:
        if capability not in before:
            raise SpecsRefused("capability `%s`: its description was not read, so the change "
                               "cannot be applied to it" % capability)
        after[capability] = _apply_one(capability, before[capability], change)
    return after


# ── What the change was approved against ─────────────────────────────────────

def _touched(change):
    """What the change does to each requirement it names, `{capability: {name:
    (what the ticket says of it, does it only bring the name in)}}`, the names
    without their numbers."""
    said = {c: {} for c in change["capabilities"]}

    def add(capability, header, text, new):
        name = _name_of(capability, header)
        was = said[capability].get(name)
        said[capability][name] = (was[0] + "\n" + text if was else text,
                                  new and (was is None or was[1]))
    for pair in change["renames"]:
        if pair["from"] and pair["to"]:          # a half alone is refused when it is applied
            for side, text in (("from", "renames it to `%s`" % daw_change.bare(pair["to"])),
                               ("to", "gives this name to `%s`" % daw_change.bare(pair["from"]))):
                add(pair["capability"], pair[side], text, side == "to")
    for req in change["requirements"]:
        add(req["capability"], req["header"],
            "removes it" if req["delta"] == "REMOVED" else
            "\n".join(_requirement(daw_change.bare(req["header"]), req["body"])),
            req["delta"] == "ADDED")
    return said


def _requirements_of(capability, text, names):
    """`{name: its text or None}` of a description, headings without numbers and
    the blank lines at the end left out, so neither makes a difference."""
    if text is None or not text.strip():
        return dict.fromkeys(names)
    doc = _Description(capability, text)
    found = {name: doc.find(name) for name in names}
    return {name: None if at is None else "\n".join(_trimmed(doc.blocks[at][1]))
            for name, at in found.items()}


def _digests(texts, change):
    """`{capability: {name: sha256 or None}}` of what the change touches."""
    return {c: {name: _digest(text) for name, text in
                _requirements_of(c, texts[c], names).items()}
            for c, names in _touched(change).items()}


def _conflicts(ticket, texts, change, approved):
    """The requirements of `change` that `texts` no longer has as `approved` does."""
    out = []
    for capability, names in _touched(change).items():
        now = _requirements_of(capability, texts[capability], names)
        for name, (ours, new) in names.items():
            if (_digest(now[name]) != approved[capability][name]
                    and not (new and now[name] is None)):
                out.append({"ticket": ticket, "capability": capability, "requirement": name,
                            "now": now[name], "ours": ours})
    return out


# ── The descriptions at a commit ─────────────────────────────────────────────

def _git(root, cannot, *args, **how):
    """git's answer in `root`, as bytes. One it could not give is `SpecsUnknown`:
    what git `cannot` do, then the question, why, and how to go on."""
    got = ask.git(root, *args, raw=True, **how)
    if not got.asked:
        raise SpecsUnknown("git cannot %s (%s)" % (cannot, str(got.failure).rstrip(".")))
    if not got.yes and got.code not in how.get("no", ()):
        raise SpecsUnknown("git cannot %s (%s)" % (cannot, got.said))
    return got


def _merge_base(root):
    """`daw_coverage.merge_base`, or `SpecsUnknown`."""
    try:
        return daw_coverage.merge_base(root)
    except ask.CouldNotAsk as why:
        raise SpecsUnknown("git cannot say where the branch left the default one (%s)" % why)


def _text(data, rel):
    """The bytes as the text every reader here compares: UTF-8, `\\n` endings."""
    try:
        return data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise SpecsRefused("%s is not UTF-8 text" % rel)


def shown(text):
    """Text of the repository, safe on a person's terminal: no credential of a
    worker, and no control character that could drive it."""
    return "".join(c for c in daw_worker.scrub(text)
                   if c in "\n\t" or unicodedata.category(c) != "Cc")


def _digest(text):
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def _at_commit(root, base, rel):
    """The text of `rel` at the commit `base`, None when it is not there.

    What git cannot read raises SpecsUnknown: a shallow clone or a commit that
    is not here must never read as a capability with no description."""
    data = _blob_at(root, base, rel)
    return None if data is None else _text(data, "%s at %s" % (rel, base))


def _blob_at(root, base, rel):
    """The bytes of the regular file `rel` at the commit `base`, None when it is
    not there. Raises as `_at_commit` does."""
    if not isinstance(base, str) or not base or base.startswith("-"):
        raise SpecsUnknown("%r names no commit to read the descriptions at" % (base,))
    _commit_at(root, base, "read the commit %s, where the descriptions are read" % base)
    out = _git(root, "read %s at %s" % (rel, base), _LITERAL, "ls-tree", "-z", base, "--", rel).out
    if not out:
        return None
    mode, kind, sha = out.split(b"\t", 1)[0].decode("ascii").split(" ")
    if kind != "blob" or mode == "120000":
        raise SpecsRefused("%s is not a file at %s" % (rel, base))
    return _git(root, "read %s at %s" % (rel, base), "cat-file", "blob", sha).out


def _commit_at(root, name, cannot):
    """The commit `name` stands for; one that names none is `SpecsUnknown`."""
    got = _git(root, cannot, "rev-parse", "--verify", "--quiet", name + "^{commit}", no=(1,))
    if not got.yes:
        raise SpecsUnknown("git cannot %s (it names no commit here)" % cannot)
    return got.out.decode("ascii").strip()


def _parsed(root, ticket):
    """(`openspec/changes/<name>`, its parsed deltas) of the ticket."""
    try:
        change = daw_change.find_change(root, ticket)
        if change is None:
            raise SpecsRefused("ticket %s has no OpenSpec change to apply" % ticket)
        daw_receipt.change_files(root, change)      # its caps, and no symlink in it
        return change, daw_change.parse_change(root, change)
    except (daw_change.ChangeError, daw_receipt.SealError) as why:
        raise SpecsRefused(str(why))
    except (OSError, UnicodeDecodeError) as exc:
        raise SpecsUnknown("the change of ticket %s cannot be read (%s: %s)"
                           % (ticket, type(exc).__name__, exc))


def _listed_at(root, commit, *folder):
    """The names the tree of `commit` has in `openspec/changes/`, or in a folder of it."""
    out = _git(root, "list the changes at %s" % commit, "ls-tree", "-z", "--name-only", commit,
               "--", "/".join(daw_change.CHANGES + folder + ("",))).out
    return [os.fsdecode(path).rsplit("/", 1)[-1] for path in out.split(b"\0") if path]


def _archived_at(root, commit):
    """The names of the changes the tree of `commit` has archived."""
    found = map(daw_change.ARCHIVED_NAME.match, _listed_at(root, commit, daw_change.ARCHIVE))
    return {m.group(1) for m in found if m}


def _archived_here(root, ticket, base):
    """The names of the changes this branch has archived: the working tree's.

    For a `base` older than today's (a receipt's own, asked about after the
    branch took the default branch), the tree of the last commit that wrote the
    ticket's receipt: what arrived after it is not what the ticket rested on."""
    got = _git(root, "read the commit %s" % base, "rev-parse", "--verify", "--quiet",
               "%s^{commit}" % base, no=(1,))
    if got.yes and got.out.decode("ascii").strip() not in (_merge_base(root)[0],
                                                           _merge_head(root)):
        out = _git(root, "read the history of the receipt %s" % RECEIPT, _LITERAL, "log", "-1",
                   "--format=%H", "--", _rel(root, _receipt_path(root, ticket))).out
        if out.strip():
            return _archived_at(root, out.decode("ascii").strip())
    try:
        return {name for _, name in daw_change._archived(root)}
    except daw_change.ChangeError as why:
        raise SpecsUnknown(str(why))


def _ticket_folders(root):
    """The IDs with a folder here, the longest first: `feat-007a-x` is FEAT-007a's."""
    try:
        listed = os.listdir(_full(root, daw_state.TICKETS))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SpecsUnknown("%s cannot be read (%s)" % (daw_state.TICKETS, type(exc).__name__))
    return sorted((t for t in listed if daw_state.ticket_id_ok(t)), key=lambda t: (-len(t), t))


def _ticket_named(folders, change):
    """The ticket of `folders` a change's name starts with, or None."""
    return next((t for t in folders if change.startswith(t.lower() + "-")), None)


def _witnessed(root, ticket):
    """The moments the ticket's receipt was witnessed, in the journal's order."""
    return [str(r.get("at") or "") for r in daw_tests._journal(root, ticket)
            if r.get("record") == "receipt" and r.get("name") == RECEIPT]


def _stacked(root, ticket, capabilities, base, without=()):
    """The changes of other tickets this branch carries and `base` does not have:
    `[(ticket, its parsed change)]`, in the order their receipts were written,
    the names in `without` left out.

    Each counts only with the receipt the step wrote for it, whole and
    witnessed. A change `base` has archived is in its descriptions already, and
    is dropped by name before any file of it is read."""
    names = _archived_here(root, ticket, base) - _archived_at(root, base)
    folders, found = _ticket_folders(root), []
    for name in sorted(names.difference(without)):
        other = _ticket_named(folders, name)
        if other == ticket:
            continue
        said = "%s/%s, which this branch has and %s does not" % (
            "/".join(daw_change.CHANGES), name, base[:12])
        held = _bytes(_receipt_path(root, other)) if other else None
        if held is None:
            place = _full(root, _place(root, "/".join(daw_change.CHANGES + (name,))))
            if any(os.path.lexists(os.path.join(place, "specs", *c.split("/"), "spec.md"))
                   for c in capabilities):
                raise SpecsRefused("%s, was archived with no receipt %s%s, so what it did to the "
                                   "descriptions is not known" % (
                                       said, RECEIPT, " of ticket " + other if other else ""))
            continue
        if _of_no_change(held):
            continue
        why = receipt_problem(root, other)
        if why:
            raise SpecsRefused("%s, is ticket %s's, whose receipt %s cannot be used: %s"
                               % (said, other, RECEIPT, why))
        found.append((_witnessed(root, other)[0], other))
    return [(other, _parsed(root, other)[1]) for _, other in sorted(found)]


def _place(root, change):
    """`daw_change.change_folder`, its refusal as this module's."""
    try:
        return daw_change.change_folder(root, change)
    except daw_change.ChangeError as why:
        raise SpecsRefused(str(why))


def _of_no_change(data):
    """Is this the receipt of a ticket that changed no behaviour?"""
    try:
        body = json.loads(data.decode("utf-8"))
    except ValueError:
        return False
    return not _malformed(body) and body["change"] is None


def _texts_at(root, change, commit):
    return {c: _at_commit(root, commit, description_path(c)) for c in change["capabilities"]}


def _approval_digest(root, change):
    """The sha256 of the change as DEFINE approves it: without the TEST lines
    PLAN writes in it later (#210), which are no other text of the change."""
    return _digest(daw_receipt.change_defined(root, change))


def approval_line(root, ticket, state):
    """The record the edge DEFINE -> PLAN leaves in the ticket's journal: the
    change approved, and each requirement it touches as HEAD describes it. The
    digests are what is compared later: a rebase or a clone can lose the commit.
    None for a ticket the step is not for, for a fix with no change, and for a
    type that owes none and has none."""
    if not applies(state) or (_change_named(root, ticket) is None
                              and may_leave(root, ticket, state)):
        return None
    commit = _commit_at(root, "HEAD", "read HEAD, the commit the change is approved against")
    name, change = _parsed(root, ticket)
    return {"record": APPROVED, "ticket": ticket, "change": name,
            "change_sha256": _approval_digest(root, name), "commit": commit,
            "requirements": _digests(_texts_at(root, change, commit), change)}


def _approved(root, ticket, change):
    """What the ticket's change was approved against, as `_digests`, or None
    when nothing says it: the last approval of the change as it is now, or, for
    a ticket approved before there was one, the commit its define receipt came
    with."""
    sealed = _approval_digest(root, change["change"])
    lines = [r for r in daw_tests._journal(root, ticket)
             if r.get("record") == APPROVED and r.get("change") == change["change"]
             and r.get("change_sha256") == sealed]
    if lines:
        held, want = lines[-1].get("requirements"), _touched(change)
        if not (isinstance(held, dict)
                and all(isinstance(held.get(c), dict) and set(held[c]) == set(want[c])
                        for c in want)):
            raise SpecsUnknown("the approval of %s in the journal of ticket %s does not say what "
                               "it was approved against" % (change["change"], ticket))
        return held
    receipt = _rel(root, os.path.join(daw_state.receipts_dir(root, ticket),
                                      "prd-validated-" + sealed[:12]))
    out = _git(root, "say when ticket %s was approved" % ticket, _LITERAL, "log", "--format=%H",
               "--", receipt).out
    commits = out.decode("ascii").split()
    return _digests(_texts_at(root, change, commits[-1]), change) if commits else None


def _checked(root, ticket, texts, change):
    """Raise SpecsConflict when `texts` is not what the change was approved
    against; else say whether that is known."""
    approved = _approved(root, ticket, change)
    found = _conflicts(ticket, texts, change, approved) if approved is not None else []
    if found:
        raise SpecsConflict(found)
    return approved is not None


def _before(root, ticket, capabilities, base, check=False, without=()):
    """The descriptions of `capabilities` at `base`, with the changes this
    branch is stacked on applied; `check` stops on one of those that `base` is
    in conflict with, which would be written over it."""
    texts = {c: _at_commit(root, base, description_path(c)) for c in capabilities}
    for other, parsed in _stacked(root, ticket, capabilities, base, without):
        shared = [c for c in parsed["capabilities"] if c in texts]
        parsed = dict(parsed, capabilities=shared, **{
            k: [r for r in parsed[k] if r["capability"] in shared]
            for k in ("requirements", "renames")})
        try:
            if check:
                _checked(root, other, texts, parsed)
            texts = apply_change(texts, parsed)
        except SpecsConflict as why:
            why.how = ("Ticket %s is under this one: settle it on that ticket's branch, and take "
                       "that branch here" % other)
            raise
        except SpecsRefused as why:
            raise SpecsRefused("the change of ticket %s, which this branch is stacked on, does "
                               "not apply to %s: %s" % (other, base[:12], why))
    return texts


def base_descriptions(root, ticket, base):
    """`{capability: text or None}`: the descriptions the ticket's change touches
    as the commit `base` has them, with the changes of other tickets that were
    applied on this branch and that `base` does not have applied first, in the
    order of their receipts. Raises as `compute` does."""
    return _before(root, ticket, _parsed(root, ticket)[1]["capabilities"], base)


def _compute(root, ticket, parsed, base, without=()):
    """(before, after, whether what the change was approved against is known)."""
    before = _before(root, ticket, parsed["capabilities"], base, check=True, without=without)
    known = _checked(root, ticket, before, parsed)
    return before, apply_change(before, parsed), known


def compute(root, ticket, base):
    """`(before, after)`, both `{capability: text or None}`: the descriptions the
    ticket's change touches as `base_descriptions` gives them, and the same with
    the change applied, wherever its folder is now. Reads nothing under
    `openspec/specs/` from disk and writes nothing. Raises SpecsRefused
    (SpecsConflict when a requirement is not the one the change was approved
    against), or SpecsUnknown with its reason when `base` cannot be read."""
    return _compute(root, ticket, _parsed(root, ticket)[1], base)[:2]


# ── The working tree ─────────────────────────────────────────────────────────

def _full(root, rel):
    return os.path.join(root, *rel.split("/"))


def _rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, "/")


def _no_symlink(root, rel):
    """Refuse a path that goes through a symlink or out of the repository."""
    parts = rel.split("/")
    for n in range(1, len(parts) + 1):
        if os.path.islink(os.path.join(root, *parts[:n])):
            raise SpecsRefused("%s is a symlink, and DAW writes through none"
                               % "/".join(parts[:n]))
    if not daw_receipt._inside(_full(root, rel), root):
        raise SpecsRefused("%s is outside the repository" % rel)


def _on_disk(root, rel):
    """The bytes of a description in the working tree, None when it is absent."""
    _no_symlink(root, rel)
    path = _full(root, rel)
    if not os.path.lexists(path):
        return None
    if not os.path.isfile(path):
        raise SpecsRefused("%s is not a file" % rel)
    with open(path, "rb") as fh:
        return fh.read()


def _put(root, rel, data):
    """Write `rel` with one rename, or remove it (None) and its empty folder."""
    path = _full(root, rel)
    if data is None:
        if os.path.lexists(path):
            os.unlink(path)
        _prune(root, os.path.dirname(path))
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # In DAW's own ignored folder, under one name: a run killed between the two
    # leaves nothing in the tree, and the next one writes over it.
    tmp = os.path.join(root, daw_state.SESSIONS, "specs.tmp")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as fh:
        fh.write(data)
    if os.path.exists(path):
        shutil.copymode(path, tmp)
    os.replace(tmp, path)


def _prune(root, folder):
    """Remove the folders left empty, up to `openspec/specs` or `openspec/changes`."""
    stops = (_full(root, SPECS), _full(root, "/".join(daw_change.CHANGES)))
    while folder not in stops and folder.startswith(stops):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def _encoded(text, like):
    """The text's bytes, with the line endings of the file it replaces."""
    if text is None:
        return None
    if like is not None and b"\r\n" in like:
        text = text.replace("\n", "\r\n")
    return text.encode("utf-8")


def _move(root, src, dst):
    """One rename of the change's folder, when it is not done already."""
    if os.path.isdir(_full(root, src)) and not os.path.lexists(_full(root, dst)):
        os.makedirs(os.path.dirname(_full(root, dst)), exist_ok=True)
        os.rename(_full(root, src), _full(root, dst))
        _prune(root, os.path.dirname(_full(root, src)))


def _index_entries(root, rels):
    """What the index holds under `rels`: [(mode, sha, stage, path from the top)]."""
    out = _git(root, "read its index", _LITERAL, "ls-files", "-s", "-z", "--full-name", "--",
               *rels).out
    entries = []
    for line in out.split(b"\0"):
        if line:
            meta, path = line.split(b"\t", 1)
            entries.append(tuple(meta.split(b" ")) + (path,))
    return entries


def _stage(root, rels):
    """`git add` of exactly these paths, removals included. Only what is staged
    already or is on disk is named: git refuses a path that is neither."""
    rels = [r for r in rels if os.path.lexists(_full(root, r)) or _index_entries(root, [r])]
    if rels:
        _git(root, "stage %s" % ", ".join(rels), _LITERAL, "add", "-A", "--", *rels, act=True)


def _index_as(root, rels, entries):
    """The index under `rels`, back to exactly `entries`."""
    lines = [b"0 " + sha + b"\t" + path for _, sha, _, path in _index_entries(root, rels)]
    lines += [mode + b" " + sha + b" " + stage + b"\t" + path
              for mode, sha, stage, path in entries]
    if lines:
        _git(root, "put its index back", "update-index", "-z", "--index-info", act=True,
             data=b"\0".join(lines) + b"\0")


def _bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _write_bytes(path, data):
    if data is None:
        if os.path.lexists(path):
            os.unlink(path)
            try:
                os.rmdir(os.path.dirname(path))      # only when nothing else is in it
            except OSError:
                pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


class _Back:
    """How to put the tree back: the undo of a step, called with nothing.

    Returns None, or what could not be put back. Each part is tried whatever
    happened to the one before it. A step that wrote only its receipt has no
    file, no move (None) and no path, and its undo leaves the index alone."""

    def __init__(self, root, ticket, files, move, paths, receipt, journal, entries):
        self.root, self.ticket, self.files, self.move = root, ticket, files, move
        self.paths, self.receipt, self.journal, self.entries = paths, receipt, journal, entries

    def _index(self):
        if self.entries is None:
            _stage(self.root, self.paths)
        else:
            _index_as(self.root, self.paths, self.entries)

    def __call__(self):
        parts = [(rel, lambda rel=rel, data=data: _put(self.root, rel, data))
                 for rel, data in self.files.items()]
        if self.move:
            parts.append((self.move[1], lambda: _move(self.root, *self.move)))
        parts += [("the index", self._index),
                  (RECEIPT, lambda: _write_bytes(_receipt_path(self.root, self.ticket),
                                                 self.receipt)),
                  (daw_state.TICKET_JOURNAL, lambda: _write_bytes(
                      daw_state.ticket_journal_path(self.root, self.ticket), self.journal))]
        failed = []
        for name, put in parts:
            try:
                put()
            except (OSError, ValueError) as exc:
                failed.append("%s (%s)" % (name, exc))
        return ("could not put back " + ", ".join(failed)) if failed else None


def _nothing():
    """The undo of a step that did nothing."""
    return None


# ── The receipt ──────────────────────────────────────────────────────────────

def _receipt_path(root, ticket):
    return os.path.join(daw_state.receipts_dir(root, ticket), RECEIPT)


def _rows(before, after):
    """The receipt's `specs`: each description with its two digests."""
    return {description_path(c): {"before": _digest(before[c]), "after": _digest(after[c])}
            for c in before}


def _malformed(body):
    """How `body` breaks the receipt's contract, or None."""
    def or_null(value, ok):
        return value is None or (isinstance(value, str) and bool(ok(value)))
    keys = {"change", "change_sha256", "archived", "base", "specs", "unchanged"}
    if not isinstance(body, dict) or set(body) != keys:
        return "its keys are not %s" % ", ".join(sorted(keys))
    if not (or_null(body["change"], daw_receipt.CHANGE_PATH.match)
            and or_null(body["change_sha256"], _SHA256.match)
            and or_null(body["archived"], _ARCHIVED.match)
            and or_null(body["unchanged"], str.strip)):
        return "`change`, `change_sha256`, `archived` or `unchanged` is not what it says it is"
    if not isinstance(body["base"], str) or not _COMMIT.match(body["base"]):
        return "`base` is not a commit"
    specs = body["specs"]
    if not isinstance(specs, dict):
        return "`specs` is not an object"
    for rel, row in specs.items():
        if (not _DESCRIPTION.match(rel) or ".." in rel.split("/") or not isinstance(row, dict)
                or set(row) != {"before", "after"}
                or not all(or_null(row[k], _SHA256.match) for k in row)):
            return "`specs` has a row that is not a description with its two digests: %s" % rel
    return None


def receipt_problem(root, ticket, commits=False):
    """Why `receipts/specs-applied.json` is not the one the step wrote for this
    ticket, or None. `daw verify` asks (V1), of the `commits` alone, and then
    `ask.CouldNotAsk` goes up when git does not say what they change. It does not
    apply the change again."""
    try:
        with open(_receipt_path(root, ticket), encoding="utf-8") as fh:
            body = json.load(fh)
    except (OSError, ValueError) as exc:
        return "it cannot be read (%s)" % type(exc).__name__
    why = _malformed(body)
    if why:
        return why
    try:
        change = daw_change.find_change(root, ticket)
        if body["change"] != change:
            return "it is of %s, and ticket %s's change is %s" % (body["change"], ticket, change)
        if change is None:
            why = _unchanged_problem(root, ticket, body, commits)
            if why:
                return why
        else:
            place = daw_change.change_folder(root, change)
            if body["archived"] != place:
                return "it says the change was archived at %s, and it is at %s" % (
                    body["archived"], place)
            if body["change_sha256"] != _digest(daw_receipt.change_sealed(root, change)):
                return "the archived change is not the one that was applied: %s was edited" % place
    except (daw_change.ChangeError, daw_receipt.SealError, SpecsRefused, SpecsUnknown,
            OSError) as exc:
        return str(exc)
    if daw_tests.read_named(root, ticket, RECEIPT) != body:
        return ("the ticket's journal does not record these bytes: it was written or edited by "
                "hand, and only the step on the edge into CLOSEOUT writes it")
    return None


def _unchanged_problem(root, ticket, body, commits=False):
    """Why the ticket may not have this receipt of no change, or None."""
    state = ticket_state(root, ticket)
    if not applies(state) or not may_leave(root, ticket, state, commits):
        return ("it says ticket %s has no change, and only a FIX or a QUICK-FIX, or a type that "
                "owes none by the files it names and changes, leaves the descriptions as they are"
                % ticket)
    if body["archived"] or body["change_sha256"] or body["specs"]:
        return "it says nothing changed, and names what did"
    if body["unchanged"] != _left_as_is(root, ticket, state, commits)[0]:
        return "its reason is not the one %s gives" % (
            "the files the ticket names" if owes_no_change(root, ticket, state, commits)
            else approved_document(ticket, state["tier"]))
    return None


def _without_last_witness(data):
    """The journal's bytes without the witness a run cut before its state was
    written left at the end: nothing else is ever written after it."""
    lines = (data or b"").splitlines(keepends=True)
    while lines:
        try:
            rec = json.loads(lines[-1].decode("utf-8"))
        except ValueError:
            break
        if not (isinstance(rec, dict) and rec.get("record") == "receipt"
                and rec.get("name") == RECEIPT):
            break
        lines.pop()
    return b"".join(lines) if data is not None else None


# ── The step, and going back over it ─────────────────────────────────────────

def missing_tests(root, texts):
    """`[(capability, scenario, test)]` for each TEST line of `texts`
    (`{capability: a spec.md's text}`) whose file is not there or does not hold
    the name; `test` is `<file>::<name>`. Empty when all exist.

    A line that is not well formed, and a file that is no regular one or is
    reached through a symlink, is missing, and is never opened."""
    out = []
    for capability, text in texts.items():
        for _, scenario, mark in daw_change.test_lines(text or ""):
            if not mark["file"]:
                out.append((capability, scenario, mark["text"]))
                continue
            try:
                _no_symlink(root, mark["file"])
                there = daw_tests.holds_test(root, mark["file"], mark["name"])
            except SpecsRefused:
                there = False
            if not there:
                out.append((capability, scenario, "%s::%s" % (mark["file"], mark["name"])))
    return out


def _written(parsed):
    """`{capability: text}` of the requirements the change adds or modifies."""
    texts = {}
    for req in parsed["requirements"]:
        if req["delta"] in ("ADDED", "MODIFIED"):
            texts.setdefault(req["capability"], []).extend(
                ["### Requirement: " + req["header"]] + req["body"])
    return {c: "\n".join(lines) for c, lines in texts.items()}


def _owes_tests(root, ticket, state):
    """Does the ticket owe the test of each scenario its change writes? Not when
    its Spec was approved before #210. A fix with `specs` is newer than the TEST
    lines: a receipt of its fix-plan with none is from before it had a change,
    not from before the rule."""
    return is_fix(state.get("tier")) or not daw_receipt.approved_before_tests(
        root, ticket, folder=daw_state.receipts_dir(root, ticket))


def _tested(root, parsed):
    """Refuse a change that writes a scenario whose test does not exist. Only
    what the change adds or modifies is asked: a requirement no ticket touches
    owes nothing here."""
    missing = missing_tests(root, _written(parsed))
    if missing:
        raise SpecsRefused("%s. Write the test, with that name in that file; if the line is "
                           "wrong, go back to PLAN and correct it in the change" % "; ".join(
                               "capability `%s`, scenario `%s`: its test `%s` does not exist" % row
                               for row in missing))


def _not_ignored(root, rels):
    got = _git(root, "say whether openspec/ is ignored", "check-ignore", "-z", "--stdin",
               no=(1,), data=b"\0".join(os.fsencode(r) for r in rels) + b"\0")
    if got.yes:
        raise SpecsRefused("git ignores %s, so the ticket's commit could not carry it. Take it "
                           "out of .gitignore" % os.fsdecode(got.out.split(b"\0")[0]))


def _in_index(root, rel):
    """The text the index holds for `rel`: None when it has none, False while
    git has it in conflict."""
    entries = _index_entries(root, [rel])
    if not entries:
        return None
    if len(entries) > 1 or entries[0][2] != b"0":
        return False
    out = _git(root, "read %s in its index" % rel, "cat-file", "blob",
               entries[0][1].decode("ascii")).out
    return _text(out, "%s in the index" % rel)


def _not_by_hand(root, ticket, base, against, own):
    """Refuse a fix over a description somebody edited by hand (#211): each one
    that differs from the merge base, on disk or in the index, new ones too,
    holds what the tickets under this one left there. `own` are the capabilities
    of the ticket's own change, which the step compares by itself. By content,
    so however it was written: by a tool, a shell or a commit."""
    listed = set()
    diff = ("diff", "--name-only", "--no-renames", "--no-ext-diff", "--relative", "-z")
    for args in (diff + (base,), diff + ("--cached", base),
                 ("ls-files", "--others", "--exclude-standard", "-z")):
        out = _git(root, "say which descriptions differ from %s" % base[:12], _LITERAL, *args,
                   "--", SPECS).out
        listed |= {os.fsdecode(path) for path in out.split(b"\0") if path}
    for rel in sorted(listed):
        _no_symlink(root, rel)
    caps = {m.group(1): rel for rel in listed for m in [_DESCRIPTION.match(rel)]
            if m and m.group(1) not in own}
    if not caps:
        return
    left, edited = _before(root, ticket, sorted(caps), base, check=True), []
    for cap, rel in sorted(caps.items()):
        data = _on_disk(root, rel)
        if ((None if data is None else _text(data, rel)) != left[cap]
                or _in_index(root, rel) != left[cap]):
            edited.append(rel + _way_back(root, rel, {_digest(left[cap])}, base))
    if edited:
        raise SpecsRefused(shown(
            "%s: not what %s (%s) describes, and no change of ticket %s says why. Put back what "
            "was edited by hand; a FIX that alters what is described writes it as an OpenSpec "
            "change in DEFINE, and DAW applies it" % (", ".join(edited), against, base[:12],
                                                     ticket)))


def _write_receipt(root, ticket, body):
    """The step's receipt, when it is not there already, and as it is read back."""
    if daw_tests.read_named(root, ticket, RECEIPT) != body:
        daw_tests.write_receipt(root, ticket, RECEIPT, body)
    why = receipt_problem(root, ticket)
    if why:
        raise SpecsUnknown("the receipt %s did not land: %s" % (RECEIPT, why))


def _keep(root, ticket, base, reason):
    """The step of a ticket that leaves the descriptions as they are: its receipt,
    which says why, and nothing else. Returns the undo."""
    journal = _bytes(daw_state.ticket_journal_path(root, ticket))
    if os.path.lexists(_receipt_path(root, ticket)):       # a cut run's, as in `run_step`
        journal = _without_last_witness(journal)
    undo = _Back(root, ticket, {}, None, [], None, journal, None)
    try:
        _write_receipt(root, ticket, {"change": None, "change_sha256": None, "archived": None,
                                      "base": base, "specs": {}, "unchanged": reason})
    except BaseException as exc:
        left = undo()
        if isinstance(exc, (OSError, SpecsUnknown)):
            raise SpecsUnknown("%s%s" % (exc, "; and DAW " + left if left else ""))
        raise
    return undo


def run_step(root, ticket, state):
    """Apply the ticket's change, archive it and write its receipt; for a ticket
    that leaves the descriptions as they are, the receipt alone. Returns the
    undo: a callable that puts everything back.

    Every check runs before the first write. Nothing records how far a run got:
    each action is skipped when its result is there, an archived folder keeps
    its first date and the receipt holds no moment, so a run after a cut one
    ends with the same tree. A ticket the step is not for gets a no-op.
    Raises SpecsRefused or SpecsUnknown, with nothing changed.
    """
    if not applies(state):
        return _nothing
    base, against = _merge_base(root)
    if base is None:
        raise SpecsUnknown("the descriptions are read where the branch left the default one, and "
                           "there is %s" % against)
    if may_leave(root, ticket, state):
        reason, change = _left_as_is(root, ticket, state)
        _not_by_hand(root, ticket, base, against,
                     _parsed(root, ticket)[1]["capabilities"] if change else [])
        if change is None:
            return _keep(root, ticket, base, reason)
    change, parsed = _parsed(root, ticket)
    before, after, known = _compute(root, ticket, parsed, base)
    if not known:
        print("daw-transition: %s." % (_UNKNOWN % ticket), file=sys.stderr)
    if _owes_tests(root, ticket, state):
        _tested(root, parsed)
    rels = {description_path(c): c for c in before}
    raw, done = {}, False
    for rel, cap in rels.items():
        raw[rel] = _on_disk(root, rel)
        text = None if raw[rel] is None else _text(raw[rel], rel)
        if text not in (before[cap], after[cap]):
            raise SpecsRefused(
                "%s holds neither what %s (%s) describes nor what %s makes of it, so writing it "
                "would lose an edit. If it was edited by hand, put it back (`git checkout %s -- "
                "%s`, or remove it if it is not there) and say it in the change; if another "
                "branch brought it, run `%s`" % (rel, against, base[:12], change, base[:12], rel, COMMAND))
        done = done or (text == after[cap] and text != before[cap])
    place = daw_change.change_folder(root, change)
    name = change.rsplit("/", 1)[-1]
    target = place if place != change else "/".join(
        daw_change.CHANGES + (daw_change.ARCHIVE, "%s-%s" % (daw_receipt.now_iso()[:10], name)))
    _no_symlink(root, target)
    _not_ignored(root, [target + "/proposal.md"]
                 + ["%s/specs/%s/spec.md" % (target, c) for c in before]
                 + [rel for rel, cap in rels.items() if after[cap] is not None])
    digest = _digest(daw_receipt.change_sealed(root, change))
    body = {"change": change, "change_sha256": digest, "archived": target, "base": base,
            "specs": _rows(before, after),
            "unchanged": None}
    paths = list(rels) + [change, target]
    journal = _bytes(daw_state.ticket_journal_path(root, ticket))
    # A run that finishes a cut one is undone to before the step, not to the
    # half-done tree it found.
    resumed = done or place != change or os.path.lexists(_receipt_path(root, ticket))
    undo = _Back(root, ticket,
                 {rel: _encoded(before[cap], raw[rel]) for rel, cap in rels.items()}
                 if resumed else raw,
                 (target, change), paths, None,
                 _without_last_witness(journal) if resumed else journal,
                 None if resumed else _index_entries(root, paths))
    try:
        for rel, cap in rels.items():
            if raw[rel] is None or _text(raw[rel], rel) != after[cap]:
                _put(root, rel, _encoded(after[cap], raw[rel]))
        _move(root, change, target)
        _write_receipt(root, ticket, body)
        _stage(root, paths)
    except BaseException as exc:
        left = undo()
        if isinstance(exc, (OSError, SpecsUnknown)):
            raise SpecsUnknown("%s%s" % (exc, "; and DAW " + left if left else ""))
        raise
    return undo


def _way_back(root, rel, known, base):
    """The command that gives `rel` one of the `known` texts, or nothing."""
    out = _git(root, "read the history of %s" % rel, _LITERAL, "log", "-n", "50", "--format=%H",
               "--", rel).out
    for commit in [base] + out.decode("ascii").split():
        text = _at_commit(root, commit, rel)
        if _digest(text) in known:
            return " (`%s`)" % (
                "%s %s" % ("git rm -f --" if _index_entries(root, [rel]) else "rm",
                           shlex.quote(rel)) if text is None else
                "git checkout %s -- %s" % (commit[:12], shlex.quote(rel)))
    return ""


def revert_step(root, ticket, state):
    """Going back from CLOSEOUT: the descriptions without the ticket's change,
    the change open again and the receipt gone. Returns its own undo.

    They are read where the branch rests today, so what the default branch
    brought since the step stays. A requirement another ticket changed does not
    stop it: going back is how that is settled. It refuses, naming the file and
    the command that puts it back, when a description holds nothing DAW wrote:
    somebody edited it since, and that edit is not DAW's to drop.
    """
    if not applies(state):
        return _nothing
    receipt = _bytes(_receipt_path(root, ticket))
    body = daw_tests.read_named(root, ticket, RECEIPT)
    if body is not None and not _malformed(body) and body["change"] is None:
        # It changed no description, so there is nothing to lose: only the receipt goes.
        undo = _Back(root, ticket, {}, None, [], receipt,
                     _bytes(daw_state.ticket_journal_path(root, ticket)), None)
        _write_bytes(_receipt_path(root, ticket), None)
        return undo
    try:
        change = daw_change.find_change(root, ticket)
        place = daw_change.change_folder(root, change) if change else None
    except daw_change.ChangeError as why:
        raise SpecsRefused(str(why))
    if receipt is None and place == change:
        return _nothing                  # the step never ran here, or was taken back
    if (body is None or _malformed(body) or not body["archived"] or body["change"] != change
            or place not in (change, body["archived"])):
        raise SpecsRefused("the receipt %s is missing, or it is not the one the step wrote, so "
                           "what it did cannot be taken back. Restore it from the ticket's last "
                           "commit" % RECEIPT)
    caps = {rel: _DESCRIPTION.match(rel).group(1) for rel in body["specs"]}
    base = _merge_base(root)[0] or body["base"]
    before = _before(root, ticket, list(caps.values()), base)
    try:
        after = apply_change(before, _parsed(root, ticket)[1])
    except SpecsRefused:
        after = before                   # it does not apply today: nobody can have written it
    texts, raw = {rel: before[cap] for rel, cap in caps.items()}, {}
    for rel, row in body["specs"].items():
        raw[rel] = _on_disk(root, rel)
        now = _digest(None if raw[rel] is None else _text(raw[rel], rel))
        known = {row["after"], row["before"], _digest(texts[rel]), _digest(after[caps[rel]])}
        if now not in known:
            raise SpecsRefused("%s was edited after the step wrote it, and going back would lose "
                               "that edit. Put it back as it was%s, and say the edit in the change"
                               % (rel, _way_back(root, rel, known, base)))
    archived = body["archived"]
    paths = list(texts) + [change, archived]
    _no_symlink(root, archived)
    undo = _Back(root, ticket, raw, (change, archived), paths, receipt,
                 _bytes(daw_state.ticket_journal_path(root, ticket)),
                 _index_entries(root, paths))
    try:
        for rel, text in texts.items():
            _put(root, rel, _encoded(text, raw[rel]))
        _move(root, archived, change)
        _stage(root, paths)
        _write_bytes(_receipt_path(root, ticket), None)
    except BaseException as exc:
        left = undo()
        if isinstance(exc, (OSError, SpecsUnknown)):
            raise SpecsUnknown("%s%s" % (exc, "; and DAW " + left if left else ""))
        raise
    return undo


# ── DEFINE: does the change apply? (F-PRD-13, W-PRD-07) ──────────────────────

def _scenario_names(lines):
    """The scenarios of a requirement, by name; one that was only a number by its place."""
    return [head for kind, head in daw_change.headings(_scenarios_named(lines))
            if kind == "scenario"]


def _dropped(before, change):
    """`[(capability, requirement, scenario)]`: what the description has and the
    text a MODIFIED puts in its place does not. A REMOVED drops nothing: it says so."""
    was, out = {}, []
    for pair in change["renames"]:                 # by the name it has in the description
        old, new = daw_change.bare(pair["from"]), daw_change.bare(pair["to"])
        was[pair["capability"], new] = was.pop((pair["capability"], old), old)
    for req in change["requirements"]:
        if req["delta"] != "MODIFIED":
            continue
        cap, name = req["capability"], daw_change.bare(req["header"])
        held = was.get((cap, name), name)
        text = _requirements_of(cap, before[cap], [held])[held]
        kept = _scenario_names(req["body"])
        for scenario in _scenario_names((text or "").split("\n")):
            if scenario in kept:
                kept.remove(scenario)
            else:
                out.append((cap, name, scenario))
    return out


def try_change(root, ticket):
    """The ticket's change tried over the descriptions its branch rests on
    today, in memory: what `daw specs apply` reads, and nothing is written.
    Returns `_dropped`. Raises SpecsRefused when it does not apply, naming the
    capability and the requirement, and SpecsUnknown when git cannot say."""
    base = _base_now(root)[0]
    parsed = _parsed(root, ticket)[1]
    before = _before(root, ticket, parsed["capabilities"], base, check=True)
    apply_change(before, parsed)
    return _dropped(before, parsed)


# ── The branch took the default branch: the change, applied again ────────────

def _merge_head(root):
    """The commit an open merge brings, or None with no merge open."""
    out = _git(root, "say whether a merge is open", "rev-parse", "--git-path", "MERGE_HEAD").out
    held = _bytes(os.path.join(root, os.fsdecode(out).rstrip("\n")))
    if held is None:
        return None
    heads = held.decode("ascii", "replace").split()
    if len(heads) > 1:
        raise SpecsRefused("the open merge brings %d branches at once, and the descriptions of "
                           "one would be written over the others'. Merge them one by one"
                           % len(heads))
    if not heads or not _COMMIT.match(heads[0]):
        raise SpecsUnknown("MERGE_HEAD names no commit")
    return heads[0]


def _base_now(root):
    """(commit, what it is, whether a merge is open): where the descriptions
    this branch rests on are read today."""
    base, against = _merge_base(root)
    if base is None:
        raise SpecsUnknown("the descriptions are read where the branch left the default one, and "
                           "there is %s" % against)
    head = _merge_head(root)
    if head is None:
        return base, against, False
    if not _git(root, "compare the open merge with %s" % against, "merge-base", "--is-ancestor",
                base, head, no=(1,)).yes:
        raise SpecsRefused("the open merge brings %s, which does not have what this branch took "
                           "from %s already (%s), so its descriptions are older than the branch's. "
                           "Finish or abort that merge, and take the default branch"
                           % (head[:12], against, base[:12]))
    return head, "the open merge", True


def carried(state):
    """The state with the tier and the `specs` of its ticket, also once it is
    closed or paused: at IDLE they are the ones its last entry in the history
    carries."""
    if state.get("phase") != daw_state.IDLE:
        return state
    last = _last_entry(state)
    return dict(state, specs=last.get("specs"), tier=last.get("tier"))


def _last_entry(state):
    history = state.get("history") or []
    return history[-1] if history and isinstance(history[-1], dict) else {}


def _ticket_here(root):
    """(ticket, its state) of the branch, as `ticket_state` reads it."""
    try:
        kind, path, _ = daw_state.resolve(root)
        if kind == "legacy":
            return (daw_state._read_json(path) or {}).get("ticket"), {}
        ticket = daw_state.branch_ticket(root)
    except ask.CouldNotAsk as why:
        raise SpecsUnknown("which ticket this branch is of is not known (%s)" % why)
    if ticket is None:
        raise SpecsRefused("this branch names no ticket with a folder in %s/. In a rebase, run it "
                           "when the rebase ends" % daw_state.TICKETS)
    return ticket, ticket_state(root, ticket)


def _change_named(root, ticket):
    """`daw_change.find_change`, its refusal as this module's."""
    try:
        return daw_change.find_change(root, ticket)
    except daw_change.ChangeError as why:
        raise SpecsRefused(str(why))


def _as_staged(root, rel):
    """Is the file on disk the one the index holds, with no conflict on it?"""
    out = _git(root, "say whether %s has changes" % rel, _LITERAL, "status", "--porcelain", "-z",
               "--no-renames", "--untracked-files=all", "--", rel).out
    return not out or out[1:2] == b" "


def _in_conflict(root):
    """The descriptions git left in conflict."""
    out = _git(root, "say what is in conflict", "ls-files", "-u", "-z", "--", SPECS).out
    paths = (os.fsdecode(line.split(b"\t", 1)[1]) for line in out.split(b"\0") if line)
    return {rel for rel in paths if _DESCRIPTION.match(rel)}


def _cut_receipt(root, ticket, body):
    """Is the receipt on disk the one a run cut before its witness left: `body`
    itself, over a committed one of the same change?"""
    try:
        held = json.loads(_bytes(_receipt_path(root, ticket)).decode("utf-8"))
        was = json.loads(_at_commit(root, "HEAD", _rel(root, _receipt_path(root, ticket))))
        return held == body and was["change_sha256"] == body["change_sha256"]
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def apply_again(root):
    """Write the descriptions of the branch's ticket again over what is there
    now: the merge base with the default branch, or what an open merge brings.

    With the change applied already, they are written with it, and until the
    `pr` gate is claimed the receipt says the new base; before CLOSEOUT they
    are what the other tickets wrote. It stages what it writes, which also
    settles git's conflict on those files, and commits nothing.

    Returns `{"ticket", "base", "written": [paths], "said": [notices]}`. Raises
    SpecsRefused or SpecsUnknown, with nothing changed.
    """
    ticket, state = _ticket_here(root)
    done = {"ticket": ticket, "base": None, "written": [], "said": []}
    if not applies(state):
        done["said"].append("ticket %s keeps no description: only one classified with "
                            "`specs: \"daw\"` does" % ticket)
        return done
    base, against, merging = _base_now(root)
    if _change_named(root, ticket) is None:
        if state["phase"] == "DEFINE":
            done["said"].append("ticket %s has no change yet, so there is nothing of it to write"
                                % ticket)
            return done
        if may_leave(root, ticket, state):
            done["said"].append("ticket %s has no change: it leaves the descriptions as they are, "
                                "so there is nothing of it to write" % ticket)
            return done
    done["base"] = base
    change, parsed = _parsed(root, ticket)
    name = change.rsplit("/", 1)[-1]
    place = _place(root, change)
    applied = place != change or os.path.lexists(_receipt_path(root, ticket))
    landed = name in _archived_at(root, base)      # its pull request was merged
    if landed or state["phase"] == "DEFINE":
        # In DEFINE the change is still being written: it is approved, over what
        # is there by then, on the way out.
        before = after = _before(root, ticket, parsed["capabilities"], base, check=True)
    else:
        try:
            before, after, known = _compute(root, ticket, parsed, base)
        except SpecsConflict as why:
            if daw_state.closed_in_state(root, ticket) and why.conflicts[0]["ticket"] == ticket:
                why.how = ("The ticket is closed, so it has no edge back: abort the merge if one is "
                           "open, and write the correction as a new ticket")
            raise
        if not known:
            done["said"].append(_UNKNOWN % ticket)
    target = after if applied else before
    rels = {description_path(c): c for c in before}
    body = {"change": change, "change_sha256": _digest(daw_receipt.change_sealed(root, change)),
            "archived": place, "base": base,
            "specs": _rows(before, after),
            "unchanged": None}
    # Once the pull request is open DAW writes nothing in the ticket's folder.
    open_still = (state["phase"] != daw_state.IDLE
                  and (state.get("gates") or {}).get("pr") is not True)
    if applied:
        why = receipt_problem(root, ticket)
        if why and not (open_still and _cut_receipt(root, ticket, body)):
            raise SpecsRefused("the receipt %s of ticket %s cannot be used: %s"
                               % (RECEIPT, ticket, why))
    torn, raw, todo = _in_conflict(root), {}, []
    for rel, cap in rels.items():
        raw[rel] = _on_disk(root, rel)
        text = None if raw[rel] is None else _text(raw[rel], rel)
        staged = _as_staged(root, rel)
        if text != target[cap] and rel not in torn and (
                not staged if merging else text != _at_commit(root, "HEAD", rel)):
            raise SpecsRefused("%s has an edit nobody committed, and writing it again would lose "
                               "it. Put it back (`git checkout %s-- %s`, or remove it if it is new) "
                               "and say it in the change"
                               % (rel, "" if merging else "HEAD ", rel))
        if text != target[cap] or not staged:
            todo.append(rel)
    kept = [rel for rel in todo if target[rels[rel]] is not None]
    if kept:
        _not_ignored(root, kept)
    for rel in sorted(torn - set(rels)):
        done["said"].append("%s is in conflict too, and the change of %s does not touch it: it is "
                            "the ticket's under this one, or yours to settle" % (rel, ticket))
    proof = [_rel(root, _receipt_path(root, ticket)),
             _rel(root, daw_state.ticket_journal_path(root, ticket))]
    ours = applied and open_still and not landed
    renew = ours and daw_tests.read_named(root, ticket, RECEIPT) != body
    # A run cut before it staged the receipt left it written and not staged.
    paths = todo + (proof if renew or (ours and not _as_staged(root, proof[0])) else [])
    undo = _Back(root, ticket, {rel: raw[rel] for rel in todo}, (place, place), paths,
                 _bytes(_receipt_path(root, ticket)),
                 _bytes(daw_state.ticket_journal_path(root, ticket)),
                 _index_entries(root, paths) if paths else [])
    try:
        for rel in todo:
            if raw[rel] is None or _text(raw[rel], rel) != target[rels[rel]]:
                _put(root, rel, _encoded(target[rels[rel]], raw[rel]))
        if renew:
            daw_tests.write_receipt(root, ticket, RECEIPT, body)
            why = receipt_problem(root, ticket)
            if why:
                raise SpecsUnknown("the receipt %s did not land: %s" % (RECEIPT, why))
        _stage(root, paths)
    except BaseException as exc:
        left = undo()
        if isinstance(exc, (OSError, SpecsUnknown)):
            raise SpecsUnknown("%s%s" % (exc, "; and DAW " + left if left else ""))
        raise
    done["written"] = paths
    return done


# ── What `daw verify` asks (V7, #209): all of it, recomputed from git ────────

PASS, FAIL, NO_VERDICT = "PASS", "FAIL", "NO VERDICT"     # as `daw_verify` writes them
COMMITS_READ = 50                      # how far back the applied change is looked for


def _one_line(text):
    """`shown` on one line, so a name of the repository cannot write a row of
    its own, and with nothing a terminal cannot encode."""
    text = re.sub(r"\s+", " ", shown(text)).strip()
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def _said(why):
    """A refusal without the requirements' texts, which a row does not carry."""
    if not isinstance(why, SpecsConflict):
        return str(why)
    return "the change of ticket %s was approved over another text of the requirement %s" % (
        why.conflicts[0]["ticket"], ", ".join("`%s`" % c["requirement"] for c in why.conflicts))


def verify_findings(root, ticket, state):
    """V7: `[(verdict, subject, reason)]` of a ticket the step is for, `state` as
    `carried` reads it. A failing row names the file at fault; with none, one
    passing row names the ticket. The changes older tickets left open are named
    in a passing row of their own. Writes nothing, in the tree or the index."""
    rows = []

    def fail(subject, reason):
        rows.append((FAIL, subject, reason))
    try:
        good = _judge(root, ticket, state, fail)
        if not rows:
            rows.append((PASS, ticket, good))
        left = _left_open(root, ticket)
        if left:
            rows.append((PASS, ticket, "left open by older tickets, and in no description: %s. "
                         "`openspec archive` is still their step" % ", ".join(left)))
    except SpecsRefused as why:
        subject = _place_at_fault(root, ticket)
        if subject not in [row[1] for row in rows]:      # said already, of the same receipt
            fail(subject, _said(why))
    except (SpecsUnknown, OSError) as why:
        rows.append((NO_VERDICT, ticket, str(why)))
    return [(verdict, _one_line(subject), _one_line(reason)) for verdict, subject, reason in rows]


def _place_at_fault(root, ticket):
    """The file of a refusal that names none: the receipt, or before there is
    one the ticket's change."""
    if os.path.lexists(_receipt_path(root, ticket)):
        return _rel(root, _receipt_path(root, ticket))
    try:
        return daw_change.find_change(root, ticket) or "/".join(daw_change.CHANGES)
    except daw_change.ChangeError:
        return "/".join(daw_change.CHANGES)


def _judge(root, ticket, state, fail):
    """V7's questions, in order: the step ran, the archived change is the one it
    applied, the receipt recomputes at its own base, the descriptions hold what
    they should at today's, and the branch removed no test they name. Each file
    at fault goes to `fail`; returns what a run with none of them says."""
    receipt = _rel(root, _receipt_path(root, ticket))
    change = _change_named(root, ticket)
    body = _receipt_body(root, ticket)
    at = state["phase"] if state["phase"] != daw_state.IDLE else _last_entry(state).get("from")
    if body is None and at == "CLOSEOUT":
        fail(receipt, "missing: %s on the way into CLOSEOUT, which writes it, and nothing says that "
             "ran. Restore it from the ticket's commits" % (
                 "the change of ticket %s is applied" % ticket if change else
                 "ticket %s says why it leaves the descriptions as they are" % ticket))
        return None
    if body is not None:
        if body["change"] != change:
            fail(receipt, "it is of %s, and ticket %s's change is %s"
                 % (body["change"], ticket, change))
            return None
        edited = _edited(root, change, body) if change else []
        for subject, reason in edited:
            fail(subject, reason)
        if edited:
            return None                  # there is no change left to recompute with
    base, against = _merge_base(root)
    if base is None:
        raise SpecsUnknown("the descriptions are read where the branch left the default one, and "
                           "there is %s" % against)
    parsed = _parsed(root, ticket)[1] if change else None
    if body is not None:
        why = _not_recomputed(root, ticket, parsed, body, base)
        if why:
            fail(receipt, "it is not what the change makes of the descriptions at its own base, "
                 "%s: %s" % (body["base"][:12], why))
    known, texts = _descriptions(root, ticket, change, parsed, body, base, fail)
    _removed_tests(root, ticket, state, parsed if body is not None else None, texts, base, fail)
    said = "%s holds what %s (%s) describes" % (SPECS, against, base[:12])
    if change is None:
        return "%s, %s" % (said, "and ticket %s has no change" % ticket if body is None else
                           "which ticket %s leaves as they are, and its receipt says why" % ticket)
    if body is None:
        return said + ": the ticket's change is applied on the way into CLOSEOUT"
    return "%s with the ticket's change in it, and the receipt recomputes%s" % (
        said, "" if known else ". " + _UNKNOWN % ticket)


def _receipt_body(root, ticket):
    """The ticket's receipt, None when there is none. Who wrote it is V1's question."""
    data = _bytes(_receipt_path(root, ticket))
    if data is None:
        return None
    try:
        body = json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise SpecsRefused("it cannot be read (%s)" % type(exc).__name__)
    why = _malformed(body)
    if why:
        raise SpecsRefused(why)
    return body


def _edited(root, change, body):
    """`[(file, reason)]` where the change is not the one the receipt seals.

    The receipt has one digest for the whole change, so which file it is comes
    from git: the newest commit whose files seal to that digest."""
    place = _place(root, change)
    try:
        if _digest(daw_receipt.change_sealed(root, change)) == body["change_sha256"]:
            return []
        now = dict(daw_receipt.change_files(root, change))
    except daw_receipt.SealError as why:
        return [(place, str(why).replace(change + "/", place + "/"))]
    was = _files_sealed(root, change, {change, place, body["archived"] or place},
                        body["change_sha256"])
    if was is None:
        return [(place, "it is not the change that was applied: a file of it was edited, added or "
                 "removed since, and git cannot tell which, because no commit it still has holds "
                 "the one that was")]
    out = []
    for rel in sorted(set(now) | set(was)):
        if now.get(rel) != was.get(rel) and not rel.endswith(".validation.md"):
            how = "added" if rel not in was else "removed" if rel not in now else "edited"
            out.append((place + rel[len(change):], "%s after the change was applied. Put it back: "
                        "what a ticket did to the descriptions is not rewritten" % how))
    return out


def _files_sealed(root, change, places, sealed):
    """`{path: text}` of the change in the newest commit where it seals to `sealed`."""
    places = sorted(places)
    out = _git(root, "read the history of %s" % change, _LITERAL, "log", "-n", str(COMMITS_READ),
               "--format=%H", "--", *places).out
    for commit in out.decode("ascii").split():
        for place in places:
            files = _files_at(root, commit, place, change)
            if _digest("".join("%s\0%s\0" % item for item in files
                               if not item[0].endswith(".validation.md"))) == sealed:
                return dict(files)
    return None


def _files_at(root, commit, place, change):
    """What `daw_receipt.change_files` gives, of a commit's tree: the files under
    `place` as (the open path, the text), in its order. Nothing for a tree it
    would refuse, which no receipt was ever made of."""
    cannot = "read %s at %s" % (place, commit)
    out = _git(root, cannot, "ls-tree", "-r", "-l", "-z", commit, "--", place + "/").out
    found, total = [], 0
    for line in filter(None, out.split(b"\0")):
        meta, path = line.split(b"\t", 1)
        mode, kind, sha, size = meta.split()
        if kind != b"blob" or mode == b"120000":
            return []
        total += int(size)
        found.append((change + os.fsdecode(path)[len(place):], sha))
    if not found or len(found) > daw_receipt.SEAL_MAX_FILES or total > daw_receipt.SEAL_MAX_BYTES:
        return []
    out = _git(root, cannot, "cat-file", "--batch",
               data=b"\n".join(s for _, s in found) + b"\n").out
    files, at = [], 0
    for path, sha in found:
        end = out.find(b"\n", at)
        head = out[at:end].split()
        if end < 0 or len(head) != 3:
            raise SpecsUnknown("git cannot read %s at %s (its answer is cut short)"
                               % (path, commit))
        at = end + 1 + int(head[2])
        try:
            text = out[end + 1:at].decode("utf-8")
        except UnicodeDecodeError:
            return []
        files.append((path, text.replace("\r\n", "\n").replace("\r", "\n")))
        at += 1

    def walked(item):                    # `os.walk`: a folder's files, then its folders
        *folders, name = item[0].split("/")
        return [(1, f) for f in folders] + [(0, name)]
    return sorted(files, key=walked)


def _not_recomputed(root, ticket, parsed, body, base):
    """Why the receipt is not what the change makes at the receipt's own base,
    or None.

    After a rebase the commit that wrote the receipt sits over tickets that
    landed later, and `_archived_here` counts them as under this one. So it is
    asked again without the ones today's base has: first those whose receipt is
    younger than this one, which the ticket cannot have rested on, then all. A
    receipt that is not honest is none of the three."""
    if parsed is None:
        return "it has descriptions, and no change" if body["specs"] else None
    folders, own = _ticket_folders(root), _witnessed(root, ticket)
    landed = _archived_at(root, base) - _archived_at(root, body["base"])

    def younger(name):
        other = _ticket_named(folders, name)
        seen = _witnessed(root, other) if other else []
        return bool(own and seen) and seen[0] > own[-1]
    first = None
    for without in [set()] + [names for names in (set(filter(younger, landed)), landed) if names]:
        try:
            rows = _rows(*_compute(root, ticket, parsed, body["base"], without)[:2])
            if rows == body["specs"]:
                return None
            why = "the digests of %s are others" % ", ".join(
                rel for rel in sorted(set(rows) | set(body["specs"]))
                if rows.get(rel) != body["specs"].get(rel))
        except SpecsRefused as exc:
            why = _said(exc)
        first = first or why
    return first


def _changed(root, base):
    """The capabilities whose description is not the one `base` has."""
    paths = set()
    for args in (("diff-index", "-r", "--name-only", "--relative", "-z", base),
                 ("ls-files", "--others", "--exclude-standard", "-z")):
        out = _git(root, "compare %s with %s" % (SPECS, base), _LITERAL, *args, "--", SPECS).out
        paths.update(os.fsdecode(path) for path in out.split(b"\0"))
    return {m.group(1) for m in map(_DESCRIPTION.match, paths) if m}


def _descriptions(root, ticket, change, parsed, body, base, fail):
    """Each description holds what `base` says with the changes under the ticket
    in it and, once the step ran, the ticket's own. Returns whether what the
    change was approved against is known, and `{capability: text}` of what is
    described: as it should be, never as somebody left it, and with the ticket's
    change in it before the step too, so the test of a requirement it removes
    may go with the code. One in conflict is not there: its row says it."""
    own, known = parsed["capabilities"] if parsed else [], True
    landed = change is not None and change.rsplit("/", 1)[-1] in _archived_at(root, base)

    def conflict(why):
        for capability in sorted({c["capability"] for c in why.conflicts}):
            fail(description_path(capability), "%s, which %s changed since. `%s` prints both "
                 "versions, and how to go on" % (_said(SpecsConflict(
                     [c for c in why.conflicts if c["capability"] == capability])),
                     base[:12], COMMAND))
    try:
        if body is None or parsed is None or landed:
            want = _before(root, ticket, own, base, check=True)
        else:
            _, want, known = _compute(root, ticket, parsed, base)
    except SpecsConflict as why:
        conflict(why)
        want = {}
    changed = _changed(root, base)
    for capability in sorted(changed.difference(own)):
        try:
            want.update(_before(root, ticket, [capability], base, check=True))
        except SpecsConflict as why:
            conflict(why)
        except SpecsRefused as why:
            fail(description_path(capability), "no change behind it: %s" % why)
    for capability, text in sorted(want.items()):
        rel = description_path(capability)
        try:
            raw = _on_disk(root, rel)
            if (None if raw is None else _text(raw, rel)) != text:
                fail(rel, _why_not(root, ticket, capability, own, body, base, text))
        except SpecsRefused as why:
            fail(rel, str(why))
    if body is None and own and want.keys() >= set(own):
        try:
            want.update(apply_change({c: want[c] for c in own}, parsed))
        except SpecsRefused:
            pass                         # it says nothing of them until it applies
    for capability in _described_at(root, base).difference(own, changed):
        data = _bytes(_full(root, description_path(capability)))     # git says it is the base's
        want[capability] = _lenient(data or b"")
    return known, want


def _described_at(root, commit):
    """The capabilities the tree of `commit` describes, in a regular file."""
    out = _git(root, "list %s at %s" % (SPECS, commit), _LITERAL, "ls-tree", "-r", "-z", commit,
               "--", SPECS + "/").out
    entries = (line.split(b"\t", 1) for line in out.split(b"\0") if line)
    paths = (os.fsdecode(path) for meta, path in entries if meta.startswith(b"100"))
    return {m.group(1) for m in map(_DESCRIPTION.match, paths) if m}


def _removed_tests(root, ticket, state, applied, texts, base, fail):
    """The TEST lines of `texts` whose test this branch removed (#212): one row
    for each description, naming every one.

    The branch removed a test that is there at `base`, and one a change applied
    on the branch brought: `applied`, the ticket's own once the step ran, or one
    under it. A test `base` had lost already is not this branch's, nor is one
    the ticket has still to write."""
    for capability, text in sorted(texts.items()):
        rel, gone = description_path(capability), []
        missing = missing_tests(root, {capability: text})
        if not missing:
            continue
        marks = {"%s::%s" % (mark["file"], mark["name"]): mark
                 for _, _, mark in daw_change.test_lines(text) if mark["file"]}
        was, brought = _tests_named(_read_at(root, base, rel)), None
        for _, scenario, test in missing:
            if test in marks and _test_at(root, base, marks[test]):
                gone.append((scenario, test))
            elif test not in was:
                if brought is None:
                    brought = _tests_brought(root, ticket, state, applied, capability, base)
                if test in brought:
                    gone.append((scenario, test))
        if gone:
            fail(rel, "this branch removed the test of %s. Put it back in that file, under that "
                 "name, or say in an OpenSpec change where the test is now" % ", ".join(
                     "scenario `%s`: `%s`" % item for item in gone))


def _tests_named(text):
    """The tests the TEST lines of a text name, as `missing_tests` writes them."""
    return {"%s::%s" % (mark["file"], mark["name"]) if mark["file"] else mark["text"]
            for _, _, mark in daw_change.test_lines(text or "")}


def _tests_brought(root, ticket, state, applied, capability, base):
    """The tests the changes applied on this branch name in `capability`, of the
    tickets that owe them."""
    changes = [(other, ticket_state(root, other) or {}, parsed)
               for other, parsed in _stacked(root, ticket, [capability], base)]
    if applied is not None:
        changes.append((ticket, state, applied))
    return {test for who, held, parsed in changes if _owes_tests(root, who, held)
            for test in _tests_named(_written(parsed).get(capability))}


def _test_at(root, commit, mark):
    """`daw_tests.holds_test` of a TEST line, asked of the tree of `commit`."""
    return daw_tests.names_test(_read_at(root, commit, mark["file"]) or "", mark["name"])


def _lenient(data):
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def _read_at(root, commit, rel):
    """The text of `rel` at `commit` as `holds_test` reads a file: a byte that is
    no UTF-8 is replaced, CRLF is one line ending, and what is no regular file is
    not there (None)."""
    try:
        data = _blob_at(root, commit, rel)
    except SpecsRefused:
        return None
    return None if data is None else _lenient(data)


def _why_not(root, ticket, capability, own, body, base, text):
    """Why a description does not hold `text`, and what settles it."""
    rel = description_path(capability)
    if capability in own and body is not None:
        if _digest(text) != body["specs"].get(rel, {}).get("after"):
            return ("stale: the default branch moved since the change was applied to it. Run `%s`, "
                    "which applies it again over what is there now. It writes over an edit made by "
                    "hand, so such an edit belongs in the change" % COMMAND)
        return ("edited after the step wrote it. Run `%s`, which writes it again, and say the edit "
                "in the change" % COMMAND)
    if capability in own:
        return ("no change behind it yet: ticket %s's is applied on the way into CLOSEOUT. Run "
                "`%s`, which writes what is described until then" % (ticket, COMMAND))
    under = [other for other, parsed in _stacked(root, ticket, [capability], base)
             if capability in parsed["capabilities"]]
    if under:
        return ("it is not what the change of ticket %s, under this one, makes of it: settle it on "
                "that ticket's branch, and take that branch here" % ", ".join(under))
    return ("no change behind it: neither ticket %s's nor one under it touches this capability. "
            "Put it back (`%s`), and say the edit in a change" % (ticket, (
                "git rm %s" if text is None else "git checkout %s -- %%s" % base[:12]) % rel))


def _left_open(root, ticket):
    """The changes open at today's base that nobody archived since."""
    base = _merge_base(root)[0]
    own = _change_named(root, ticket) or ""
    return [name for name in (_listed_at(root, base) if base else ())
            if daw_change.CHANGE_NAME.match(name) and name != daw_change.ARCHIVE
            and name != own.rsplit("/", 1)[-1]
            and os.path.isdir(_full(root, "/".join(daw_change.CHANGES + (name,))))]
