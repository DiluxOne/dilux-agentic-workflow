#!/usr/bin/env python3
"""The blocks of a FEATURE's spec, several at once (#118).

CODE implements the blocks one by one in one session. With `parallel.blocks`
above 1, and a spec whose blocks declare `Depends on:`, this module runs them
instead: each block in a headless run of its own, in a worktree of its own, in
the order the spec declares. It is called two ways, by `daw run` before CODE's
own session and by an interactive session as `daw.py blocks <ID> --session S`,
and it holds no rule of its own: the runs are `headless.run`'s, the models
`daw_models`', the counters and the parks `daw_park`'s, the tests and their
receipts `daw_tests`', the marker `transition.py`'s, the order `block_graph`'s.

- **One attempt of a block** runs in `<repo>--wt-<id>-block-<N>`, a detached
  worktree at the ticket branch's head: the implementer; DAW's commit of the
  block's declared files, and of nothing else; the block's tests and the whole
  suite, when `tests.local` is set; the verifier's review; the architecture
  review. The reviews are runs of their own, so who reviews is not who wrote,
  and what they change is discarded. Each says its verdict in its last line,
  and one that says none failed.
- **At once**: up to `parallel.blocks`, each in a thread that waits on its
  processes. Only the main loop writes the journal, the state, the ticket
  branch and the list of worktrees. A block starts when every block it depends
  on is integrated and a place is free; it holds its place until it is
  integrated or fails.
- **Integration**, in the ticket's checkout, one block at a time: a squash
  merge, one commit per block, a `block-integrated` record and a push. The
  records are what a later start goes on from. The state's marker follows, one
  block at a time, through `transition.py --block`.
- **A conflict** undoes the merge and fails the attempt. The next one starts in
  a new worktree at the new integrated commit, with the conflict and a patch of
  what the last one did as files it reads; a failed review or test is corrected
  in the same worktree.
- **A failed attempt** (its review, its tests, a file it does not list, a
  conflict) is one failed round of the block, which `limits.review-rounds` counts and the
  model's ladder climbs. When something parks the ticket, no block starts, and
  the ones running finish and are recorded.
- **At the end**, on the ticket branch, every block's tests and the whole
  suite once. A block whose tests fail goes back; a suite only the whole of
  which fails parks `error`, because no block can be named. One that cannot
  start is recorded as skipped, and parks where `tests.local.required` is true.
- **Under `step-by-step`** a commit still waits for a person: a reviewed block
  is integrated only once its message has the seal the commit gate reads.

The prompts are fixed text with numbers and paths. What a model or a file said
(a report, a review, a failure) reaches the next run only as a file it names.
Every text goes through the redaction of `daw_worker` before it is written.

Standard library only, like every script the hooks run.
"""
import hashlib
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import block_graph  # noqa: E402
import daw_lease  # noqa: E402
import daw_levels  # noqa: E402
import daw_models  # noqa: E402
import daw_park  # noqa: E402
import daw_receipt  # noqa: E402
import daw_run  # noqa: E402
import daw_state  # noqa: E402
import daw_steps  # noqa: E402
import daw_tests  # noqa: E402
import daw_worker  # noqa: E402
import headless  # noqa: E402

KEY = "parallel.blocks"
SPEC = "docs/daw/specs/spec-%s.md"
READY, INTEGRATED, REOPENED = "block-ready", "block-integrated", "block-reopened"
# What DAW and its hooks write in a checkout, never a block's work.
RUNTIME = (daw_state.SESSIONS + "/", daw_state.WORK + "/", daw_state.JOURNAL)
SEAL = daw_park.PROPOSALS["commit"]
ROLES = (("implementer", "implement"), ("verifier", "review"), ("arch", "audit"))
_VERDICT = r"^[ \t]*(?:[-*][ \t]+)?[*`]*%s[*`]*[ \t]*:[*`]*[ \t]*(.*?)[ \t]*$"
_PASS = re.compile(r"[*_`]*(?:✅|pass(?:ed)?\b)", re.IGNORECASE)
_COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_BLOCKED = re.compile(r"^[ \t]*[*`]*BLOCKED[*`]*:[*`]*[ \t]*(\S.*?)[ \t]*$", re.MULTILINE)

HEAD = ("You are DAW's %s of block {block} of ticket {ticket}, headless, in a worktree of the "
        "ticket's branch that is this block's alone.\n"
        "The spec is {spec}: your block is `## Block {block}`, and only it. The project's "
        "conventions are in AGENTS.md. Nobody answers you here.\n")
IMPLEMENT = HEAD % "implementer (daw-implementer)" + (
    "{feedback}"
    "Write only the files your block lists: the hook refuses any other, and an attempt that "
    "changes another one fails.\n"
    "Write the block's Required tests first and see each one fail, following {testing}. When the "
    "project sets `tests.local`, `python3 {daw} test red {block}` runs them and records it, and "
    "the hook asks for that record before the code. Then write the code, following {security}, "
    "until they pass.\n"
    "Never commit, never change the spec, never write in daw/tickets/.\n"
    "End with your report: each file and what it does; each test and the assertion that failed "
    "before the code; every assumption you made where the spec left something open; what you saw "
    "outside your block and did not touch. If the block cannot be done as the spec says, change "
    "nothing more and end with one line `BLOCKED: <why>`.\n")
CORRECT = ("This is a new attempt: the last one was not integrated. Read why in {file} first, and "
           "start from that.\n")
REVIEW = (
    "`git diff {base} HEAD` is what this attempt at the block changed (what an earlier one had "
    "integrated is in the tree), and {report} is its implementer's report. Change no file: "
    "whatever you change is discarded.\n"
    "%s"
    "End your answer with one line, your verdict, exactly in this form:\n"
    "%s: PASS — <why, in one line>\n"
    "or\n"
    "%s: FAIL — <what has to change, in one line>\n")
VERIFY = HEAD % "module verifier (daw-module-verifier)" + REVIEW % (
    "Does the block meet its spec, no more and no less, with every Required test there and "
    "testing what it says? Run those tests: one that fails is a FAIL. The report must name each test's failure before the code: with no "
    "such evidence, or evidence that does not match the tests, it is a FAIL.\n",
    "verifier", "verifier")
ARCH = HEAD % "architecture auditor (daw-arch-auditor)" + REVIEW % (
    "Does what the block changed keep to the project's conventions and architecture, as "
    "AGENTS.md states them, and to {security}? One violation is a FAIL that names its file and "
    "line.\n", "arch", "arch")


class Refused(Exception):
    """The blocks do not start, or cannot go on, with the reason."""


class _Ended(Exception):
    """An attempt that ends before its block is reviewed. `kind` is `failed`
    (a round of the block), `question` or `error` (they park the ticket), or
    `stopped`."""

    def __init__(self, kind, why, lines=None, reports=()):
        super().__init__(why)
        self.kind, self.why = kind, why
        self.lines, self.reports = lines, reports


# ── Do the blocks of this ticket run here? ───────────────────────────────────

def limit(wt):
    """`parallel.blocks` as the ticket's settings resolve it."""
    try:
        return int(daw_run._setting(wt, KEY) or 1)
    except Exception as why:                                  # noqa: BLE001
        raise Refused("the settings cannot be read, so `%s` cannot be: %s" % (KEY, why))


def plan(wt, ticket):
    """`(blocks, None)` when this ticket's blocks run here, `(None, why)` when
    CODE implements them in its one session. Raises Refused when the spec
    declares an order nothing can follow."""
    st = daw_run._state(wt, ticket) or {}
    if daw_receipt.rules_tier(st.get("tier")) != "FEATURE":
        return None, "only a FEATURE's spec has blocks"
    if limit(wt) <= 1:
        return None, "`%s` is 1" % KEY
    path = os.path.join(wt, *(SPEC % ticket).split("/"))
    if st.get("graph") is not None and not os.path.lexists(path):
        owes = next((row for row in daw_steps.of_ticket(wt, st) if row["step"] == "spec"), None)
        if owes is None:
            return None, ("the ticket owes no Spec by the files it names and changes "
                          "(`daw steps %s`)" % ticket)
        raise Refused("%s is not there, and the ticket owes `spec` (%s). Go back to PLAN and write "
                      "it" % (SPEC % ticket, daw_steps.because(owes)))
    try:
        with open(path, encoding="utf-8") as fh:
            blocks = block_graph.read(fh.read())
    except (OSError, UnicodeDecodeError) as why:
        raise Refused("%s cannot be read: %s" % (SPEC % ticket, why))
    if blocks and all(b["depends"] is None for b in blocks):
        return None, ("the spec was approved before its blocks declared `Depends on:` (#118), so "
                      "nothing says which of them can run at once")
    if not block_graph.sound(blocks) or block_graph.shared_files(blocks):
        raise Refused("the blocks of %s have no sound order: validate the spec again "
                      "(F-SPEC-11, 17, 18 and 19 say what is wrong)" % (SPEC % ticket))
    return blocks, None


# ── Git, in a checkout ───────────────────────────────────────────────────────

def _git(wt, *args, **how):
    """git's answer in `wt`; one it could not give stops the blocks."""
    got = ask.git(wt, "--literal-pathspecs", "-c", "gc.auto=0", *args,
                  **dict({"timeout": 300}, **how))
    if not got.asked or not (got.yes or got.code in how.get("no", ())):
        raise Refused("git %s failed in %s: %s" % (args[0], wt, got.failure or got.said))
    return got


def _must(wt, *args):
    """What git printed, of a step the blocks cannot go on without."""
    return _git(wt, *args, act=True).line


def _names(wt, *args):
    """The paths a `-z` listing of git prints: they need not be UTF-8."""
    return [os.fsdecode(n) for n in _git(wt, *args, "-z", raw=True).out.split(b"\0") if n]


def _holds(wt, rev, path):
    """Is `path` in the commit `rev`?"""
    try:
        return ask.holds(wt, rev, path)
    except ask.CouldNotAsk as why:
        raise Refused("whether `%s` is committed is not known: %s" % (path, why))


def _worktrees(wt):
    """`[(path, branch or None)]`, the repository's own checkout first."""
    out, path, branch = [], None, None
    for line in _must(wt, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            path, branch = line[len("worktree "):], None
        elif line.startswith("branch "):
            branch = line[len("branch "):]
        elif not line and path:
            out.append((path, branch))
            path = None
    return out


class _Blocks:
    """One start of the scheduler on one ticket."""

    def __init__(self, root, wt, ticket, tool, session, env, blocks, should_stop, poll, say):
        self.root, self.wt, self.ticket = root, wt, ticket
        self.tool, self.session, self.env = tool, session, env
        self.should_stop, self.poll = should_stop, poll
        self.say = lambda line: say(daw_worker.redact(line, env)[0])
        self.blocks = {b["number"]: b for b in blocks}
        self.order = sorted(self.blocks)
        self.most = limit(wt)
        try:
            self.branch = daw_state.current_branch(wt)
        except ask.CouldNotAsk as why:
            raise Refused(str(why))
        self.stepwise = not daw_state.is_autopilot((daw_run._state(wt, ticket) or {})
                                                   .get("autonomy"))
        try:
            self.local, self.levels = daw_tests.settings(wt), daw_levels.settings(wt)
        except daw_tests.daw_config.Invalid as why:
            raise Refused("the settings cannot be read: %s" % why)
        main = _worktrees(wt)[0][0]
        self.trees = {n: "%s--wt-%s-block-%d" % (main, ticket.lower(), n) for n in self.order}
        self.events = queue.Queue()
        self.running, self.ready, self.done = {}, {}, set()
        self.kept = set()               # corrected in the worktree of their last attempt
        self.halt = None                # why every run stops now
        self.end = None                 # (how, sentence): no block starts any more

    # ── What the journal says is already there ───────────────────────────────

    def recover(self):
        """The blocks already integrated, and the ones reviewed and not yet
        integrated, from the journal and the state's marker. A block whose
        text changed since is neither."""
        last = {}
        for r in daw_park.records(self.wt, self.ticket):
            if r.get("record") in (READY, INTEGRATED, REOPENED) and r.get("block") in self.blocks:
                last[r["block"]] = r
        st = daw_run._state(self.wt, self.ticket) or {}
        now = daw_tests.block_in_progress(self.wt, st)
        for n in self.order:
            r = last.get(n)
            if r is None:
                if now is None or n < now:
                    self.done.add(n)      # an earlier session finished it, one by one
                continue
            if r.get("digest") != self.blocks[n]["digest"]:
                continue
            if r["record"] == INTEGRATED:
                self.done.add(n)
            elif r["record"] == READY and _COMMIT.fullmatch(str(r.get("commit"))) \
                    and self._has(r["commit"]):
                self.ready[n] = r         # the journal is a committed file: only a commit's name

    def _has(self, commit):
        try:
            return ask.has_commit(self.wt, commit)
        except ask.CouldNotAsk as why:
            raise Refused("whether a reviewed block is still here is not known: %s" % why)

    def _record(self, kind, n, **more):
        rec = dict(more, record=kind, ticket=self.ticket, block=n,
                   digest=self.blocks[n]["digest"], at=daw_receipt.now_iso())
        daw_park._append(self.wt, self.ticket, rec)
        return rec

    def _attempt_number(self, n):
        return 1 + sum(1 for r in daw_park._attempts(daw_park.records(self.wt, self.ticket), "run")
                       if r.get("block") == n and r.get("role") == "implement")

    def _save(self, what):
        """Commit and push the ticket's folder, when it holds something new.
        Raises Refused, with nothing committed, when it does not land."""
        rel = daw_lease._rel(self.ticket)
        if _must(self.wt, "status", "--porcelain", "--", rel.rstrip("/")):
            try:
                daw_park._save(self.wt, self.ticket, lambda _: [],
                               "\U0001f527 chore(daw): %s (%s)" % (what, self.ticket))
            except daw_park.Refused as why:
                raise Refused(str(why))

    # ── Texts: each in a file of the ticket's checkout, redacted ─────────────

    def _file(self, n, what):
        return os.path.join(self.wt, daw_state.WORK, "blocks", self.ticket,
                            "block-%d-%s" % (n, what))

    def _keep(self, n, what, text):
        path = self._file(n, what)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as fh:
            fh.write(daw_worker.redact(text, self.env)[0].rstrip("\n") + "\n")
        return path

    def _drop(self, n, *what):
        for name in what:
            if os.path.isfile(self._file(n, name)):
                os.unlink(self._file(n, name))

    def _hand(self, n, what):
        """The file, where the block's run reads it; its path there, or None."""
        path = self._file(n, what)
        if not os.path.isfile(path):
            return None
        rel = "%s/%s" % (daw_state.WORK, os.path.basename(path))
        folder, there = (os.path.join(self.trees[n], p) for p in (daw_state.WORK, rel))
        for place in (folder, there):     # never through a link a run left there
            if os.path.islink(place):
                os.unlink(place)
        os.makedirs(folder, exist_ok=True)
        shutil.copyfile(path, there)
        return rel

    def _prompt(self, job, text, **more):
        method = lambda *parts: daw_run.method_path(self.wt, *parts)          # noqa: E731
        return text.format(block=job["block"], ticket=self.ticket, spec=SPEC % self.ticket,
                           base=job["base"], daw=method("scripts", "daw.py"),
                           testing=method("rules", "testing.instructions.md"),
                           security=method("rules", "security.instructions.md"), **more)

    # ── One attempt, in its thread ───────────────────────────────────────────

    def _run_env(self, tree):
        """The environment of a block's run. The hooks find the project from
        `CLAUDE_PROJECT_DIR` or `PWD`, which would name the ticket's checkout,
        and the ticket from the branch, which a detached worktree has not."""
        env = dict(self.env, PWD=tree)
        env.pop("CLAUDE_PROJECT_DIR", None)
        env.pop("CLAUDECODE", None)       # an interactive session's own mark
        env[daw_state.DETACHED_BRANCH_ENV] = self.branch
        return env

    def _tool(self, job, who, prompt):
        """One headless run of the tool for the attempt: what it answered,
        redacted. Raises _Ended when it did not end well."""
        n, chosen = job["block"], job["chosen"][who]
        model = None if chosen["model"] == daw_models.INHERIT else chosen["model"]
        started = time.monotonic()
        got = headless.run(job["tree"], self.tool, self.ticket, "CODE", prompt, model=model,
                           env=self._run_env(job["tree"]), should_stop=lambda: self.halt,
                           capture=True, poll=self.poll, block=n, settings=self.wt)
        if got["outcome"] != "refused":   # refused, nothing ran
            self.events.put(("run", job, got["outcome"], time.monotonic() - started, chosen))
        leaked = daw_run.write_log(self.wt, self.ticket, "block-%d-%d-%s" % (n, job["attempt"], who),
                                   got.get("output"), self.env)
        files = daw_run.scrub_changes(job["tree"], self.env)
        if got["outcome"] == "stopped":
            raise _Ended("stopped", got.get("reason") or "")
        if leaked or files:
            raise _Ended("error", "a credential (%s) was in the %s's run of block %d, in %s; it "
                         "was replaced before anything was written" % (
                             ", ".join(sorted({v for _, vs in leaked + files for v in vs})
                                       or ["a worker credential"]), who, n,
                             ", ".join([s for s, _ in leaked] + ["the file %s" % f
                                                                  for f, _ in files])))
        if got["outcome"] not in ("complete", "no_progress"):
            raise _Ended("error", "the %s's run of block %d ended %s: %s"
                         % (who, n, got["outcome"], got.get("reason") or ""))
        return daw_worker.redact((got.get("output") or {}).get("stdout") or "", self.env)[0]

    def _changed(self, tree, since):
        """What the worktree holds that `since` does not, DAW's own files left out."""
        names = set(_names(tree, "diff", "--name-only", "--no-renames", since))
        names.update(_names(tree, "ls-files", "--others", "--exclude-standard"))
        own = RUNTIME + (daw_lease._rel(self.ticket),)
        return sorted(n for n in names if not n.startswith(own))

    def _put_back(self, tree, rev, paths):
        """Those paths as `rev` has them, or gone when it has none."""
        for path in paths:
            if _holds(tree, rev, path):
                _must(tree, "checkout", "--quiet", rev, "--", path)
                continue
            _must(tree, "rm", "--quiet", "--cached", "--force", "--ignore-unmatch", "--", path)
            full = os.path.join(tree, path.rstrip("/"))
            if os.path.isdir(full) and not os.path.islink(full):
                shutil.rmtree(full)
            elif os.path.lexists(full):
                os.unlink(full)

    def _attempt(self, job):
        """Implement, test and review the block. The commit and the verdicts."""
        n, tree, base = job["block"], job["tree"], job["base"]
        feedback = self._hand(n, "feedback.md")
        self._hand(n, "previous.patch")
        said = self._tool(job, "implementer", self._prompt(
            job, IMPLEMENT, feedback=CORRECT.format(file=feedback) if feedback else ""))
        self._keep(n, "report.md", said)
        blocked = _BLOCKED.search(said)
        if blocked:
            raise _Ended("question", "block %d cannot be done as the spec says: %s"
                         % (n, blocked.group(1)))
        commit = self._commit(job)
        self._test(job, commit)
        lines, reports = {}, []
        for who, text in (("verifier", VERIFY), ("arch", ARCH)):
            said = self._tool(job, who, self._prompt(job, text, report=self._hand(n, "report.md")))
            _must(tree, "reset", "--quiet", "--soft", commit)
            self._put_back(tree, commit, self._changed(tree, commit))
            passed, lines[who] = verdict(who, said)
            reports.append((who, said))
            if not passed:
                lines.setdefault("arch", "arch: not run, the verifier failed the block")
                raise _Ended("failed", lines[who], lines, reports)
        return commit, lines

    def _commit(self, job):
        """DAW's commit of what the implementer changed, on the block's base.
        It is on no branch and never pushed: the ticket branch gets the block
        by its integration."""
        n, tree, base = job["block"], job["tree"], job["base"]
        _must(tree, "reset", "--quiet", "--soft", base)      # an implementer that committed
        _must(tree, "reset", "--quiet")
        changed, files = self._changed(tree, base), self.blocks[n]["files"]
        extra = [p for p in changed if p not in files]
        if extra:
            self._put_back(tree, base, extra)
            raise _Ended("failed", "block %d changed what it does not list: %s. It was put back; "
                         "the block's files are %s" % (n, ", ".join("`%s`" % p for p in extra[:20]),
                                                       ", ".join("`%s`" % f for f in files)))
        if not changed:
            raise _Ended("failed", "block %d changed none of the files it lists" % n)
        _must(tree, "add", "--all", "--", *changed)
        _must(tree, "commit", "--quiet", "--no-verify", "--no-gpg-sign", "-m",
              "block %d of %s, attempt %d" % (n, self.ticket, job["attempt"]))
        return _must(tree, "rev-parse", "HEAD")

    def _test(self, job, commit):
        """The block's tests and the whole suite, in its worktree."""
        if self.local is None:
            return
        tree, block = job["tree"], daw_tests.find_block(
            daw_tests.read_blocks(self.wt, self.ticket), job["block"])
        try:
            daw_tests.run_green(tree, [block], self.local, self.levels, "Block %d" % job["block"],
                                should_stop=lambda: self.halt)
        except daw_tests.Skipped as why:
            if self.local.get("required") is True:
                raise _Ended("error", "the tests of block %d could not start, and "
                             "`tests.local.required` is true: %s" % (job["block"], why))
        except daw_tests.Refused as why:
            raise _Ended("stopped" if self.halt else "failed", str(why))
        self._put_back(tree, commit, self._changed(tree, commit))

    def _thread(self, job):
        try:
            result = self._attempt(job)
        except _Ended as why:
            result = why
        except Exception as exc:                              # noqa: BLE001 — a park, never a hang
            result = _Ended("error", "the attempt at block %d broke (%s: %s)"
                            % (job["block"], type(exc).__name__, exc))
        self.events.put(("ended", job, result))

    # ── The main loop: the only writer ───────────────────────────────────────

    def run(self):
        """`(how, sentence)`: `done`, `parked`, `approval`, `stopped` or `lost`."""
        if not self.branch:
            raise Refused("the checkout of %s is on no branch" % self.ticket)
        self.recover()
        # With every block integrated nothing starts from this checkout, and
        # CODE's closeout writes in it: what it left uncommitted is its own.
        if len(self.done) < len(self.order):
            self._check_start()
        try:
            self._advance()
            return self._loop()
        except (Refused, ask.CouldNotAsk) as why:
            self._finish()
            self._broke(why)
            return self.end
        finally:
            self._finish()
            if not self._lost():
                try:
                    self._save("the runs of its blocks")
                except (Refused, ask.CouldNotAsk) as why:
                    self.say("the runs' records stay local: %s" % why)

    def _broke(self, why):
        """Under way, what stops the blocks parks the ticket: nobody may be
        here to read it, and the next start would meet it again."""
        daw_run._must_park(self.wt, self.ticket, "error", str(why), self.env)
        self._park_end()

    def _finish(self):
        """Stop what still runs, and take in what it said."""
        self.halt = self.halt or "DAW: the blocks of %s stopped" % self.ticket
        for job in list(self.running.values()):
            job["thread"].join()
        self._drain()

    def _check_start(self):
        """Refused unless the ticket's checkout is what a block starts from."""
        self._check_clean()
        spec = SPEC % self.ticket
        if not _holds(self.wt, "HEAD", spec):
            raise Refused("%s is not committed, and a block's worktree has only what is" % spec)
        try:
            held = daw_lease.state_at(self.wt, "HEAD", self.ticket) or {}
        except ask.CouldNotAsk as why:
            raise Refused("the state committed on %s is not known: %s" % (self.branch, why))
        if held.get("phase") != "CODE":
            raise Refused("the state committed on %s is in %s, not in CODE"
                          % (self.branch, held.get("phase") or "no phase"))
        lacks = self._unjudged()
        if lacks:
            raise Refused("DAW is installed in the ticket's checkout and not in its commits, so a "
                          "block's worktree would have no hooks and nothing would judge its runs: "
                          "commit %s" % ", ".join("`%s`" % p for p in lacks))

    def _unjudged(self):
        """What of DAW the ticket's checkout has and its branch has not."""
        recipe = headless.load_recipe(self.tool) or {}
        needed = [".daw/scripts/hook-gate.py", (recipe.get("settings_merge") or {}).get("to")]
        needed += [w.get("to") for w in recipe.get("wiring") or []]
        return [p for p in needed if p and os.path.lexists(os.path.join(self.wt, p))
                and not _holds(self.wt, "HEAD", p)]

    def _check_clean(self):
        dirty = self._changed(self.wt, "HEAD")
        if dirty:
            raise Refused("the checkout of %s has work that is not committed (%s): commit it or "
                          "put it away, and run it again" % (
                              self.ticket, ", ".join("`%s`" % p for p in dirty[:10])))

    def _loop(self):
        while True:
            self._drain()
            if self.halt is None:
                self.halt = self.should_stop() or None
            if self.halt:
                return self._stopped()
            try:
                if self.end is None:
                    self._integrate_ready()
                if self.end is None and len(self.done) == len(self.order) and self._final():
                    return "done", ("the %d blocks of %s are implemented, reviewed and "
                                    "integrated." % (len(self.order), self.ticket))
                if self.end is None:
                    self._start()
            except (Refused, ask.CouldNotAsk) as why:
                self._broke(why)          # the blocks at work finish first
            if not self.running and self.end is not None:
                return self.end
            try:
                self._event(self.events.get(timeout=self.poll))
            except queue.Empty:
                pass

    def _lost(self):
        return self.should_stop.seen.get("why") == "lost"

    def _stopped(self):
        self._finish()
        if self._lost():
            return "lost", self.halt
        if self.should_stop.seen.get("why") == "stopped":     # the stop file, not a signal
            daw_run._park(self.wt, self.ticket, "stopped", self.halt, self.env)
        return "stopped", self.halt + "; started again, it goes on from what is integrated."

    def _drain(self):
        while True:
            try:
                self._event(self.events.get_nowait())
            except queue.Empty:
                return

    def _event(self, event):
        """What a thread said. A ticket another session took is written no more."""
        kind, job, rest = event[0], event[1], event[2:]
        if kind == "ended":
            self.running.pop(job["block"], None)
        if self._lost():
            return
        if kind == "run":
            if daw_park.record_block_run(self.wt, self.ticket, job["block"], *rest):
                self._park_end()
            return
        got = rest[0]
        if isinstance(got, _Ended):
            self._failed(job, got)
        else:
            self._reviewed(job, *got)

    def _park_end(self):
        parked = daw_park.parked_of(self.wt, self.ticket)
        if parked and self.end is None:
            self.end = ("parked", daw_park.describe(self.ticket, parked) + ".")

    def _review_file(self, job, commit, lines):
        """`.daw-work/review-block-N.md`, what the marker asks for; its digest."""
        text = "# Block %d of %s, attempt %d%s\n\n%s\n%s\n" % (
            job["block"], self.ticket, job["attempt"],
            ", commit %s" % commit[:12] if commit else "", lines["verifier"], lines["arch"])
        path = os.path.join(self.wt, daw_state.WORK, "review-block-%d.md" % job["block"])
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _reviewed(self, job, commit, lines):
        n = job["block"]
        digest = self._review_file(job, commit, lines)
        daw_park.record_round(self.wt, self.ticket, n, None, digest=digest)
        self.ready[n] = self._record(READY, n, commit=commit, base=job["base"],
                                     attempt=job["attempt"], **lines)
        self.say("block %d passed its reviews (attempt %d)" % (n, job["attempt"]))

    def _failed(self, job, why):
        n = job["block"]
        if why.kind == "stopped":
            return
        if why.kind in ("question", "error"):
            daw_run._must_park(self.wt, self.ticket, why.kind, why.why, self.env)
            return self._park_end()
        digest = self._review_file(job, None, why.lines) if why.lines else None
        self._keep(n, "feedback.md", "# Why attempt %d at block %d failed\n\n%s\n%s" % (
            job["attempt"], n, why.why,
            "".join("\n## What the %s said\n\n%s\n" % r for r in why.reports)))
        self.say("block %d failed attempt %d: %s" % (n, job["attempt"],
                                                     daw_park._clean(why.why, 300)))
        self.kept.add(n)
        self._round(n, why.why, digest)

    def _round(self, n, why, digest=None):
        """One failed round of the block, which may be its last."""
        line = daw_worker.redact(why, self.env)[0]
        if daw_park.record_round(self.wt, self.ticket, n, line, digest=digest):
            self._park_end()

    # ── Starting a block ─────────────────────────────────────────────────────

    def _start(self):
        """Every block that waits for nothing, while a place is free."""
        for n in self.order:
            if len(self.running) + len(self.ready) >= self.most:
                return
            if n in self.done or n in self.running or n in self.ready:
                continue
            if not set(self.blocks[n]["depends"]) <= self.done:
                continue
            self._check_start()           # a block that goes back may meet a closeout's work
            state = daw_run._state(self.wt, self.ticket)
            job = {"block": n, "tree": self.trees[n], "attempt": self._attempt_number(n),
                   "base": self._worktree(n),
                   "chosen": {who: daw_models.for_block(self.wt, state, self.tool, role, n)
                              for who, role in ROLES}}
            job["thread"] = threading.Thread(target=self._thread, args=(job,), daemon=True)
            self.running[n] = job
            self.say("block %d starts, attempt %d, from %s" % (n, job["attempt"],
                                                               job["base"][:12]))
            job["thread"].start()

    def _listed(self, n):
        """Is the block's worktree one git lists, under that exact path and on
        no branch? Nothing else is ever removed."""
        want = os.path.realpath(self.trees[n])
        return any(os.path.realpath(p) == want and branch is None
                   for p, branch in _worktrees(self.wt)[1:])

    def _worktree(self, n):
        """The block's worktree, and the commit it starts from: the one its
        last attempt left, to correct in it, else a new one at the ticket
        branch's head."""
        tree, head = self.trees[n], _must(self.wt, "rev-parse", "HEAD")
        if self._listed(n):
            if os.path.isdir(tree):
                base = _git(self.wt, "merge-base", _must(tree, "rev-parse", "HEAD"), head,
                            no=(1,))
                if base.yes and n in self.kept:
                    return base.line
                if base.yes:
                    self._hand_on(n, base.line)
            self._remove(n)
        if os.path.lexists(tree):
            raise Refused("%s is there and is no worktree of a block: move it away" % tree)
        _must(self.wt, "worktree", "add", "--quiet", "--detach", tree, head)
        return head

    def _hand_on(self, n, base):
        """What a worktree about to go holds of its block, as a patch the next
        attempt reads: nothing an attempt wrote is lost with its worktree."""
        tree = self.trees[n]
        _must(tree, "reset", "--quiet", "--soft", base)
        _must(tree, "reset", "--quiet")
        mine = [p for p in self._changed(tree, base) if p in self.blocks[n]["files"]]
        if not mine:
            return
        _must(tree, "add", "--all", "--", *mine)
        patch = _git(tree, "diff", "--cached", "--binary", "--no-ext-diff", base, raw=True).out
        self._keep(n, "previous.patch", patch.decode("utf-8", "surrogateescape"))
        told = "# The last attempt at block %d was stopped\n" % n
        if os.path.isfile(self._file(n, "feedback.md")):
            with open(self._file(n, "feedback.md"), encoding="utf-8") as fh:
                told = fh.read().split("\nThis worktree is new,")[0]
        self._keep(n, "feedback.md", told + "\nThis worktree is new, and holds what is integrated "
                   "by now. What the last attempt had changed is not in it: it is in "
                   "`%s/block-%d-previous.patch`, to take from what still fits.\n"
                   % (daw_state.WORK, n))

    def _remove(self, n):
        if self._listed(n):
            if os.path.isdir(self.trees[n]):
                _must(self.wt, "worktree", "remove", "--force", self.trees[n])
            _must(self.wt, "worktree", "prune")

    # ── Integrating a block ──────────────────────────────────────────────────

    def _message(self, n):
        """The block's one commit on the ticket branch. Where a person approves
        it, it names the attempt they approve: another one asks again."""
        head = "✨ feat(%s): block %d" % (self.ticket, n)
        name = daw_park._clean(daw_worker.redact(self.blocks[n]["name"], self.env)[0], 200)
        head = (head + ", " + name)[:72].rstrip(" ,") if name else head
        if not self.stepwise:
            return "%s\n\nRefs: %s\n\nAI-full: yes\n" % (head, self.ticket)
        ready = self.ready[n]
        return "%s\n\nAs reviewed at attempt %s, %s.\nRefs: %s\n\nAI-assisted: yes\n" % (
            head, ready.get("attempt"), str(ready["commit"])[:12], self.ticket)

    def _sealed(self, message):
        """Has a person seen this very message? The commit gate's question."""
        texts = []
        for rel in SEAL:
            try:
                with open(os.path.join(self.wt, rel), encoding="utf-8") as fh:
                    texts.append(fh.read().strip())
            except OSError:
                return False
        return texts[0] == message.strip() and texts[1] == daw_park.proposal_digest(message)

    def _integrate_ready(self):
        """Every reviewed block, the lowest number first. Under step-by-step,
        the one whose message a person approved, and then the next one waits."""
        while self.ready and self.end is None:
            n = min(self.ready)
            if self.stepwise:
                n = next((m for m in sorted(self.ready) if self._sealed(self._message(m))), n)
                if not self._sealed(self._message(n)):
                    path = os.path.join(self.wt, SEAL[0])
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(self._message(n))
                    self.end = ("approval", "block %d of %s is reviewed, and its commit waits for "
                                "a person (step-by-step): the message is in %s."
                                % (n, self.ticket, SEAL[0]))
                    return
            self._integrate(n)

    def _integrate(self, n):
        ready, message = self.ready[n], self._message(n)
        self._check_clean()
        self._save("the runs of its blocks")
        before = _must(self.wt, "rev-parse", "HEAD")
        base = _must(self.wt, "merge-base", "HEAD", ready["commit"])
        wrong = [p for p in _names(self.wt, "diff", "--name-only", "--no-renames", base,
                                   ready["commit"])
                 if p not in self.blocks[n]["files"]]
        if wrong:
            raise Refused("the commit of block %d holds files it does not list (%s)"
                          % (n, ", ".join(wrong[:10])))
        try:
            merged = _git(self.wt, "-c", "merge.ff=true", "merge", "--squash", "--quiet",
                          ready["commit"], act=True, no=(1,))
            clash = [] if merged.yes else self._clash(ready["commit"])
        except (Refused, ask.CouldNotAsk) as why:
            self._undo(before)
            raise Refused("block %d could not be merged: %s" % (n, why))
        if not merged.yes:
            self._undo(before)
            if clash:
                said = [l for l in (merged.out + "\n" + merged.err).splitlines()
                        if "CONFLICT" in l]
                return self._reopen(n, "it is in conflict with what is integrated, in %s"
                                    % ", ".join("`%s`" % p for p in clash[:20]), "\n".join(said))
            raise Refused("block %d could not be merged: %s"
                          % (n, merged.said))
        try:
            if not _git(self.wt, "diff", "--cached", "--quiet", "HEAD", no=(1,)).yes:
                _must(self.wt, "commit", "--quiet", "-m", message)
            commit = _must(self.wt, "rev-parse", "HEAD")
            self._carry_red(n)
        except (Refused, ask.CouldNotAsk) as why:
            self._undo(before)
            raise Refused("git refused the commit of block %d: %s" % (n, why))
        self._record(INTEGRATED, n, commit=commit,
                     verifier=ready.get("verifier"), arch=ready.get("arch"))
        try:
            self._save("block %d integrated" % n)
        except (Refused, ask.CouldNotAsk) as why:
            self._undo(before)
            raise Refused("block %d was not integrated: %s" % (n, why))
        self.ready.pop(n)
        self.done.add(n)
        if self.stepwise:
            for rel in SEAL:
                if os.path.lexists(os.path.join(self.wt, rel)):
                    os.unlink(os.path.join(self.wt, rel))
        self._drop(n, "feedback.md", "previous.patch")
        self._remove(n)
        self.say("block %d is integrated" % n)
        self._advance()

    def _clash(self, commit):
        """The paths git left in conflict. Where a file and a folder want one
        name git sets one aside as `name~HEAD`: the name is what clashes."""
        out = set()
        for path in _names(self.wt, "diff", "--name-only", "--diff-filter=U"):
            if "~" in path and not any(_holds(self.wt, rev, path) for rev in ("HEAD", commit)):
                path = path.rsplit("~", 1)[0]
            out.add(path)
        return sorted(out)

    def _undo(self, before):
        """The ticket's checkout as it was at `before`: it had nothing that was
        not committed, so what is there now is the merge's."""
        _must(self.wt, "reset", "--quiet", "--hard", before)
        self._put_back(self.wt, before, self._changed(self.wt, before))

    def _carry_red(self, n):
        """The block's red receipt, from its worktree's folder into the
        ticket's: the proof its tests failed first, which the hook asks for
        when the block goes back."""
        got = daw_tests.read_receipt(self.trees[n], self.ticket, "red", n) \
            if os.path.isdir(self.trees[n]) else None
        if got is not None:
            daw_tests.write_receipt(self.wt, self.ticket, daw_tests.receipt_name("red", n), got)

    def _advance(self):
        """Move the state's marker over the integrated blocks that follow each
        other from the first, one at a time, through `transition.py`."""
        st = daw_run._state(self.wt, self.ticket) or {}
        now = st.get("block")
        at = int(now.split("/")[0]) if now else 0
        if not now and daw_tests.block_in_progress(self.wt, st) is None:
            return                        # `none`: the last block was marked already
        for n in self.order:
            if n not in self.done:
                return
            value = "none" if n == self.order[-1] else "%d/%d" % (n, self.order[-1])
            if n <= at or (value == "none" and not at):
                continue
            self._have_review(n)
            r = subprocess.run(
                [sys.executable, os.path.join(_HERE, "transition.py"), "--state",
                 daw_state.ticket_path(self.wt, self.ticket), "--block", value, "--write"]
                + (["--session", self.session] if self.session else []),
                cwd=self.wt, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                env={k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"})
            if r.returncode != 0:
                raise Refused("the marker of block %d was not written: %s"
                              % (n, daw_lease._clean(r.stderr, 500)))
            at = n

    def _have_review(self, n):
        """The review file the marker asks for, from the journal when another
        checkout integrated the block."""
        path = os.path.join(self.wt, daw_state.WORK, "review-block-%d.md" % n)
        said = [r for r in daw_park.records(self.wt, self.ticket)
                if r.get("record") == INTEGRATED and r.get("block") == n]
        if not os.path.isfile(path) and said:
            self._review_file({"block": n, "attempt": self._attempt_number(n)},
                              said[-1].get("commit"),
                              {w: said[-1].get(w) or "" for w in ("verifier", "arch")})

    # ── Every block integrated ───────────────────────────────────────────────

    def _final(self):
        """The blocks' tests and the whole suite on the ticket branch. True
        when there is nothing left to do here."""
        if self.local is None:
            self.say("`tests.local.command` is not set, so DAW ran no test of the integrated "
                     "blocks: CODE's closeout runs the suite")
            return True
        with open(os.path.join(self.wt, *(SPEC % self.ticket).split("/")), encoding="utf-8") as fh:
            found = daw_tests.verify_findings(self.wt, self.ticket, fh.read())
        if found and found[-1][0] == "ok":
            return True                   # every green receipt is there, and fresh
        try:
            daw_tests.green_all(self.wt, self.ticket, self.local, self.levels, self._asked,
                                self.say)
        except daw_tests.Skipped as why:
            if self.local.get("required") is True:
                daw_run._must_park(self.wt, self.ticket, "error", "the blocks are integrated and "
                                   "their final tests could not start, and "
                                   "`tests.local.required` is true: %s" % why, self.env)
                self._park_end()
                return False
            self.say("the final tests could not start (%s): not proven" % why)
            self._save("the final tests of its blocks were skipped")
            return True
        except daw_tests.Failed as why:
            if self.halt:                 # stopped, not failed
                return False
            if why.number is None:
                daw_run._must_park(self.wt, self.ticket, "error", "the blocks are integrated and "
                                   "the tests fail, and no block's own do: %s" % why, self.env)
                self._park_end()
                return False
            self._reopen(why.number, "with every block integrated, its tests fail", str(why))
            return False
        except daw_tests.Refused as why:
            raise Refused(str(why))
        self._save("the final tests of its blocks pass")
        return True

    def _asked(self):
        self.halt = self.halt or self.should_stop() or None
        return self.halt

    def _reopen(self, n, why, text):
        """A block that goes back for another attempt, from the last
        integrated commit, with what happened as its feedback."""
        self.done.discard(n)
        self.ready.pop(n, None)
        self.kept.discard(n)
        self._record(REOPENED, n, why=daw_park._clean(why))
        self._keep(n, "feedback.md", "# Block %d goes back: %s\n\n%s" % (n, why, text))
        self.say("block %d goes back: %s" % (n, why))
        self._round(n, "%s: %s" % (why, text))


def in_code(root, wt, ticket, tool, session, env, should_stop, poll=2, say=None):
    """The blocks of `ticket`, in CODE, run here: `(how, sentence)` as
    `_Blocks.run` says it, or `(None, why)` when CODE's one session implements
    them. `should_stop()` is asked by the main loop alone, and its `seen` says
    a reservation was lost. Raises Refused when they do not start."""
    blocks, why = plan(wt, ticket)
    if blocks is None:
        return None, why
    lock = _lock(wt, ticket)
    try:
        return _Blocks(root, wt, ticket, tool, session, env, blocks, should_stop, poll,
                       say or (lambda line: None)).run()
    finally:
        if lock is not None:
            lock.close()


def _lock(wt, ticket):
    """One scheduler per ticket in this checkout. None where there is no flock."""
    try:
        import fcntl
    except ImportError:                                       # pragma: no cover
        return None
    path = os.path.join(wt, daw_state.SESSIONS, "blocks-%s.lock" % ticket)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fh = open(path, "a", encoding="utf-8")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise Refused("another `daw blocks` or `daw run` runs the blocks of %s here" % ticket)
    return fh


def for_session(root, ticket, session, tool=None, env=None, poll=2, say=None):
    """`daw blocks <ID> --session S`: the blocks of the ticket this checkout is
    on, for the interactive session that owns it. As `in_code`."""
    env = dict(os.environ if env is None else env)
    root = _must(root, "rev-parse", "--show-toplevel")
    kind, _, here = daw_state.resolve(root)
    if kind != "ticket" or here != ticket:
        raise Refused("this checkout is not on %s: run it in the one that is" % ticket)
    refusal = daw_lease.write_refusal(root, ticket, session)
    if refusal:
        raise Refused(refusal)
    phase = daw_run._phase(root, ticket)
    if phase != "CODE":
        raise Refused("%s is in %s, and its blocks are implemented in CODE" % (ticket, phase))
    parked = daw_park.parked_of(root, ticket)
    if parked:
        raise Refused("%s. %s" % (daw_park.describe(ticket, parked),
                                  daw_park.remedy(ticket, parked)))
    blocks, why = plan(root, ticket)
    if blocks is None:
        return None, why
    try:
        tool = daw_run.check_tool(root, tool, env)
    except daw_run.Refused as why:
        raise Refused(str(why))
    env.setdefault(daw_run.RUN_BY, daw_receipt.author(root))
    # A ticket nobody took (a repository with no origin, say) cannot be lost.
    nobody = daw_lease.owner_on_origin(root, ticket) is None
    watch = daw_run.stopper(root, root, ticket, session, "the blocks", float("inf") if nobody
                            else daw_run.OWNER_EVERY_SECONDS)
    asked = {}

    def should_stop():
        return asked.get("why") or watch()

    should_stop.seen = watch.seen
    before = {}
    if threading.current_thread() is threading.main_thread():
        # The session's shell ends a command that takes long with a signal:
        # the blocks' processes end with it, and the next start goes on.
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):
            if hasattr(signal, name):
                before[getattr(signal, name)] = signal.signal(
                    getattr(signal, name),
                    lambda *_: asked.update(why="DAW: the command was stopped"))
    try:
        return in_code(root, root, ticket, tool, session, env, should_stop, poll, say)
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def verdict(who, said):
    """`(passed, line)`: the verdict a review ended with, as the review file
    keeps it. Only a clear PASS passes."""
    found = re.findall(_VERDICT % who, said or "", re.IGNORECASE | re.MULTILINE)
    value = daw_park._clean(found[-1], 300) if found else ""
    if _PASS.match(value):
        return True, "%s: %s" % (who, value)
    if daw_park._FAILED_VERDICT.search(value):
        return False, "%s: %s" % (who, value)
    return False, "%s: FAIL — %s" % (who, "its verdict is not PASS or FAIL: " + value if value
                                     else "it ended with no `%s:` line" % who)
