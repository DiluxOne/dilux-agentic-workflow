#!/usr/bin/env python3
"""The ticket registry (#106): where a ticket is born, and the one reader of it.

A ticket's ID is allocated here and nowhere else. Its **ticket record**,
`daw/tickets/<ID>.md`, lives on the branch `daw/tickets` of the registry's
remote, which is never merged into anything. (The store's pages are "fichas";
this file is a "record", so the two words never name the same thing.)

The registry's remote is the repository's own `origin` for a standalone
repository or a monorepo. In a family it is the workspace's origin, read from
the sibling clone of the workspace `daw_workspace` names, because
`tickets.id-source` is an organization key and the workspace is where the
organization lives. For the same reason, under `tickets.id-source: issue` a
family's issues are opened and read in the workspace's repository: issue
numbers are per repository, and two members' issue #5 would both be `FEAT-5`.

`new` (what `daw new` runs) never checks out the registry branch and never
forces a push:

1. `git ls-remote --exit-code` the branch: exit 2 is "missing" (it is created,
   as `/daw-init` creates it), any other failure is "unreachable", and the
   command fails with git's reason; nothing is allocated locally, ever.
2. Fetch it into a remote-tracking ref, build the record's commit with git's
   plumbing in a temporary index (`read-tree`, `hash-object`, `update-index`,
   `write-tree`, `commit-tree -p <tip>`), as the person's own git identity,
   signed when `commit.gpgsign` says so.
3. `git push --porcelain <remote> <sha>:refs/heads/daw/tickets`. A push the
   remote refuses because its tip moved (non-fast-forward, "fetch first", a
   ref it could not lock) is fetched, rebuilt and retried, up to five attempts
   in all: under `counter` with the next number, under `issue` with the same
   issue's ID. Any other refusal fails at once with git's reason.

The record is Markdown, written only by `render` and read only by `parse`,
and both check it: the header against `daw/ticket-record.schema.json` (through
`daw_config.validate`), the table of parts in code. A violation raises
`Invalid` naming the file and the line.

Standard library only, like every script the hooks run.
"""
import json
import os
import re
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

BRANCH = "daw/tickets"
REF = "refs/heads/" + BRANCH
FOLDER = "daw/tickets"           # the records' folder on the registry branch
README = FOLDER + "/README.md"
# A ticket's notes from `/daw-explore` (#160): `daw/tickets/notes/<ID>.md`,
# written in the record's own commit, never parsed as a record. The listing of
# records is not recursive and reads only blobs, so this subtree is skipped.
NOTES = FOLDER + "/notes"
MAX_NOTES = 64 * 1024
SCHEMA = os.path.join(os.path.dirname(_HERE), "ticket-record.schema.json")
WORKSPACE_REMOTE = "daw-workspace"
ATTEMPTS = 5
TIMEOUT = 60

# The ID's prefix for each tier. FREE takes no ID.
PREFIX = {"FEATURE": "FEAT", "FIX": "FIX", "QUICK-FIX": "FIX", "DISCOVERY": "DISC"}
# DISCOVERY keeps its prefix, so its records still read and its IDs are never
# given out again; no new ticket is born in it (#160).
RETIRED = {"DISCOVERY": "DISCOVERY is no longer a tier for a new ticket: to think about "
                        "something rather than change it, run `/daw-explore`; it ends with "
                        "the tickets the user approves, created as FEATURE, FIX or QUICK-FIX"}
ID_SOURCES = ("issue", "counter")
STATUSES = ("pending", "active", "done")
TABLE_HEAD = "| Repo | Depends on | Status |"
# The fourth column (#109): `parked: <reason>` while that part's ticket is
# parked, else empty. Written only when a part is parked; a record of three
# columns reads as not parked.
TABLE_HEAD_PARKED = "| Repo | Depends on | Status | Parked |"
_PARKED = re.compile(r"^parked: ([a-z][a-z-]{0,39})$")

_ID = re.compile(r"^(FEAT|FIX|DISC)-([0-9]+)$")
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_SEP = re.compile(r"^\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|$")
_SEP4 = re.compile(r"^\|(\s*:?-{3,}:?\s*\|){4}$")
_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_URL = re.compile(r"^https?://\S+$")
_FIELDS = (("Tier", "tier"), ("Created by", "created-by"), ("Created", "created"),
           ("Issue", "issue"))
# What a push refused because the tip moved under it says: a retry rebuilds on
# the new tip. Anything else is a refusal a retry cannot change.
_MOVED = ("fetch first", "non-fast-forward", "stale info", "failed to update ref",
          "cannot lock ref", "failed to lock")

README_TEXT = """# The ticket registry

This branch, `daw/tickets`, holds one record per ticket, `daw/tickets/<ID>.md`,
written by `daw new` (docs/TICKET-RECORDS.md). An ID exists once its record is
pushed here, and never before.

It is never merged into any other branch, never checked out to be edited by
hand, and never force-pushed: protect it on the forge (no force push, no
deletion, no pull request required), as `/daw-init` prints.
"""


class Invalid(ValueError):
    """A record that breaks its schema, named by file and line."""


class Failed(Exception):
    """`daw new` could not allocate or write a ticket: the reason, for a person."""


# ── The record ───────────────────────────────────────────────────────────────

def load_schema():
    with open(SCHEMA, encoding="utf-8") as fh:
        return json.load(fh)


def _check_header(header, where):
    import daw_config
    errors = daw_config.validate(header, load_schema())
    if errors:
        raise Invalid("%s: %s" % (where, "; ".join(errors)))


def title_problem(title):
    """Why `title` cannot be a record's title, or None."""
    if not isinstance(title, str) or not title.strip():
        return "the title is empty"
    if "\n" in title or "\r" in title or "|" in title:
        return "the title has a newline or a `|`, which would break the record's header or table"
    if title.strip().startswith("-"):
        return "the title starts with `-`, which a forge CLI would read as a flag"
    if len(title) > 200:
        return "the title is over 200 characters"
    return None


def notes_problem(notes):
    """Why `notes` cannot travel with a ticket, or None."""
    if not isinstance(notes, str) or not notes.strip():
        return "the notes are empty"
    if "\x00" in notes:
        return "the notes are not text"
    if len(notes.encode("utf-8")) > MAX_NOTES:
        return "the notes are over %d bytes" % MAX_NOTES
    return None


def notes_path(ticket):
    """The notes' path on the registry branch: built only from an ID that
    passed `_ID`, never from a person's text."""
    if not _ID.match(ticket or ""):
        raise Invalid("`%s` is not a ticket ID" % (ticket,))
    return "%s/%s.md" % (NOTES, ticket)


def load_notes(root, ticket, ref=None):
    """The notes of `ticket` at the registry's tracking ref (or `ref`), as
    text, or None when it has none. Data for DEFINE, never a record."""
    ref = ref or tracking_ref(root)
    if not ref or not _ID.match(ticket or ""):
        return None
    code, text, _ = _git(root, "cat-file", "-p", "%s:%s" % (ref, notes_path(ticket)))
    return (text + "\n") if code == 0 else None


def _check_id(ticket, tier, where):
    m = _ID.match(ticket or "")
    if not m or int(m.group(2)) == 0:
        raise Invalid("%s: `%s` is not a ticket ID (FEAT-, FIX- or DISC- and a number)"
                      % (where, ticket))
    if tier in PREFIX and PREFIX[tier] != m.group(1):
        raise Invalid("%s: `%s` is a %s ID, and the tier is %s (its prefix is %s)"
                      % (where, ticket, m.group(1), tier, PREFIX[tier]))


def _check_parts(parts, rows_at, where):
    names = [p["repo"] for p in parts]
    if not parts:
        raise Invalid("%s: the table of parts has no row" % where)
    for n, (part, line) in enumerate(zip(parts, rows_at)):
        at = "%s:%d" % (where, line)
        if not _REPO.match(part["repo"]) or ".." in part["repo"]:
            raise Invalid("%s: `%s` is not a repository name" % (at, part["repo"]))
        if part["repo"] in names[:n]:
            raise Invalid("%s: the repository `%s` has two rows" % (at, part["repo"]))
        status = part["status"]
        if status not in STATUSES and not (status.startswith("dropped: ")
                                           and status[len("dropped: "):].strip()):
            raise Invalid("%s: the status `%s` is not pending, active, done or "
                          "`dropped: <why>`" % (at, status))
        for dep in part["depends"]:
            if dep not in names or dep == part["repo"]:
                raise Invalid("%s: `%s` depends on `%s`, which is not another row of the table"
                              % (at, part["repo"], dep))


def render(rec, where="the record"):
    """The record's text. Checked first: nothing writes a record that `parse`
    would refuse."""
    header = {"id": rec.get("id"), "title": rec.get("title"), "tier": rec.get("tier"),
              "created-by": rec.get("created-by"), "created": rec.get("created")}
    if rec.get("issue") is not None:
        header["issue"] = rec["issue"]
    _check_header(header, where)
    _check_id(header["id"], header["tier"], where)
    why = title_problem(header["title"])
    if why:
        raise Invalid("%s:1: %s" % (where, why))
    if not _STAMP.match(header["created"]):
        raise Invalid("%s: `Created` is not a UTC ISO stamp" % where)
    if "issue" in header and not _URL.match(header["issue"]):
        raise Invalid("%s: `Issue` is not a URL" % where)
    parts = rec.get("parts") or []
    for part in parts:
        for key in ("repo", "status"):
            if not isinstance(part.get(key), str) or "|" in part[key] or "\n" in part[key]:
                raise Invalid("%s: a part's `%s` is not a table cell" % (where, key))
    _check_parts(parts, range(1, len(parts) + 1), where)
    for part in parts:
        if part.get("parked") and not _PARKED.match("parked: %s" % part["parked"]):
            raise Invalid("%s: a part's `parked` is not a reason" % where)
    lines = ["# %s: %s" % (header["id"], header["title"]), ""]
    for label, key in _FIELDS:
        if key in header:
            lines.append("- %s: %s" % (label, header[key]))
    if any(part.get("parked") for part in parts):
        lines += ["", TABLE_HEAD_PARKED, "|------|------------|--------|--------|"]
        for part in parts:
            lines.append("| %s | %s | %s | %s |" % (
                part["repo"], ", ".join(part["depends"]) or "-", part["status"],
                ("parked: " + part["parked"]) if part.get("parked") else ""))
    else:
        lines += ["", TABLE_HEAD, "|------|------------|--------|"]
        for part in parts:
            lines.append("| %s | %s | %s |" % (part["repo"], ", ".join(part["depends"]) or "-",
                                                part["status"]))
    text = "\n".join(lines) + "\n"
    parse(text, where)                    # the writer and the reader agree, or nothing is written
    return text


def parse(text, where="the record"):
    """The record `text` holds, as a dict, or `Invalid` naming the line."""
    if not isinstance(text, str):
        raise Invalid("%s: not text" % where)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    m = re.match(r"^# ([A-Za-z0-9._-]+): (.+)$", lines[0] if lines else "")
    if not m:
        raise Invalid("%s:1: the first line is not `# <ID>: <title>`" % where)
    header = {"id": m.group(1), "title": m.group(2)}
    i = 1
    labels = dict(_FIELDS)
    while i < len(lines) and not lines[i].startswith("|"):
        line = lines[i]
        i += 1
        if not line.strip():
            continue
        f = re.match(r"^- ([A-Za-z ]+): (.*)$", line)
        if not f or f.group(1) not in labels:
            raise Invalid("%s:%d: `%s` is not a header field (%s)"
                          % (where, i, line, ", ".join(labels)))
        key = labels[f.group(1)]
        if key in header:
            raise Invalid("%s:%d: `%s` is written twice" % (where, i, f.group(1)))
        header[key] = f.group(2).strip()
    _check_header(header, where)
    _check_id(header["id"], header["tier"], "%s:1" % where)
    why = title_problem(header["title"])
    if why:
        raise Invalid("%s:1: %s" % (where, why))
    if not _STAMP.match(header["created"]):
        raise Invalid("%s: `Created` is not a UTC ISO stamp (YYYY-MM-DDTHH:MM:SSZ)" % where)
    if "issue" in header and not _URL.match(header["issue"]):
        raise Invalid("%s: `Issue` is not a URL" % where)
    head = lines[i].strip() if i < len(lines) else ""
    if head not in (TABLE_HEAD, TABLE_HEAD_PARKED):
        raise Invalid("%s:%d: the table of parts must start `%s`"
                      % (where, min(i, len(lines)) + 1, TABLE_HEAD))
    four = head == TABLE_HEAD_PARKED
    if i + 1 >= len(lines) or not (_SEP4 if four else _SEP).match(lines[i + 1].strip()):
        raise Invalid("%s:%d: the table's second line is not its separator" % (where, i + 2))
    parts, rows_at = [], []
    for n in range(i + 2, len(lines)):
        line = lines[n].strip()
        if not line:
            if any(l.strip() for l in lines[n:]):
                raise Invalid("%s:%d: the record ends with its table" % (where, n + 1))
            break
        cells = line.split("|")
        if len(cells) != (6 if four else 5) or cells[0] or cells[-1]:
            raise Invalid("%s:%d: a row of the table is `| <repo> | <depends on> | <status> |%s`"
                          % (where, n + 1, " <parked> |" if four else ""))
        repo, deps, status = (c.strip() for c in cells[1:4])
        parked = cells[4].strip() if four else ""
        if parked and not _PARKED.match(parked):
            raise Invalid("%s:%d: the Parked cell is empty or `parked: <reason>`"
                          % (where, n + 1))
        depends = [] if deps == "-" else [d.strip() for d in deps.split(",")]
        if any(not d for d in depends):
            raise Invalid("%s:%d: `Depends on` is `-` or a comma list of repositories"
                          % (where, n + 1))
        part = {"repo": repo, "depends": depends, "status": status}
        if parked:
            part["parked"] = _PARKED.match(parked).group(1)
        parts.append(part)
        rows_at.append(n + 1)
    _check_parts(parts, rows_at, where)
    header["parts"] = parts
    return header


# ── Git ──────────────────────────────────────────────────────────────────────

def _git(root, *args, env=None, stdin=None, timeout=TIMEOUT):
    """(code, stdout, stderr), never prompting."""
    e = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if env:
        e.update(env)
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True,
                           input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
                           env=e, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "", "git %s did not finish in %ds" % (args[0], timeout)
    except OSError as exc:
        return 127, "", str(exc)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def _reason(err, code):
    """git's own sentence: its first `fatal:`/`error:` line, else its first line."""
    lines = [l.strip() for l in (err or "").splitlines() if l.strip()]
    said = [l for l in lines if l.startswith(("fatal:", "error:"))] or lines
    return said[0][:300] if said else "git exited %d" % code


def _workspace_clone(root):
    """`(sibling clone, its origin URL)` of the family's workspace, or None for
    a repository in no family. Raises `Failed` when it cannot be named."""
    import daw_workspace
    try:
        ws = daw_workspace.find(root)
    except daw_workspace.Invalid as why:
        raise Failed("AGENTS.md § Repo family: %s" % why)
    if ws == daw_workspace.NO_FAMILY:
        return None
    sibling = os.path.join(os.path.dirname(os.path.abspath(root)), ws["slug"].rsplit("/", 1)[-1])
    code, url, err = _git(sibling, "remote", "get-url", "origin")
    if code != 0 or not url:
        raise Failed("the ticket registry is the workspace %s's branch `%s`, and there is no "
                     "clone of the workspace at %s to name its remote: clone it there"
                     % (ws["slug"], BRANCH, sibling))
    return sibling, url


def registry(root):
    """`(remote, tracking ref)`: where the registry branch is, and the local ref
    a fetch of it lands in. Raises `Failed` when it cannot be named."""
    ws = _workspace_clone(root)
    if ws is None:
        return "origin", "refs/remotes/origin/" + BRANCH
    return ws[1], "refs/remotes/%s/%s" % (WORKSPACE_REMOTE, BRANCH)


def issue_home(root):
    """The repository whose forge numbers the issues of `tickets.id-source:
    issue`: the workspace's clone in a family, so one numbering serves every
    member (a member's own issue #5 and its sibling's #5 would both be
    `FEAT-5`), else `root` itself. Raises `Failed` when it cannot be named."""
    ws = _workspace_clone(root)
    return root if ws is None else ws[0]


def tracking_ref(root):
    """The local ref the registry is read from, offline, or None."""
    try:
        return registry(root)[1]
    except Failed:
        return None


def probe(root, remote):
    """True when the branch exists on `remote`, False when it does not; raises
    `Failed` when the remote cannot be reached."""
    code, _, err = _git(root, "ls-remote", "--exit-code", remote, REF)
    if code == 0:
        return True
    if code == 2:
        return False
    raise Failed("the registry's remote `%s` cannot be reached: %s" % (remote, _reason(err, code)))


def fetch(root, remote=None, ref=None):
    """Fetch the registry branch into its tracking ref; its tip, or None when
    the branch does not exist. Raises `Failed` when the remote cannot be reached."""
    if remote is None:
        remote, ref = registry(root)
    if not probe(root, remote):
        return None
    code, _, err = _git(root, "fetch", "--quiet", "--no-tags", remote, "+%s:%s" % (REF, ref),
                        timeout=180)
    if code != 0:
        raise Failed("the registry branch could not be fetched from `%s`: %s"
                     % (remote, _reason(err, code)))
    code, sha, err = _git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    if code != 0:
        raise Failed("the registry branch was fetched and %s names no commit" % ref)
    return sha


def names_at(root, tip):
    """The record file names at `tip` (`FEAT-001.md`, …)."""
    if not tip:
        return []
    code, out, err = _git(root, "ls-tree", "--name-only", tip, FOLDER + "/")
    if code != 0:
        raise Failed("git could not list the registry at %s: %s" % (tip, _reason(err, code)))
    return [os.path.basename(p) for p in out.splitlines() if p.endswith(".md")
            and os.path.basename(p) != "README.md"]


def next_id(prefix, names):
    """The highest number with `prefix` among `names`, plus one, at least three digits."""
    rx = re.compile(r"^%s-(\d+)\.md$" % re.escape(prefix))
    nums = [int(m.group(1)) for m in (rx.match(n) for n in names) if m]
    return "%s-%03d" % (prefix, (max(nums) if nums else 0) + 1)


def load(root, ticket, ref=None):
    """The record of `ticket` at the registry's tracking ref (or `ref`), parsed:
    None when it has none. Raises `Invalid` for a record that breaks the schema."""
    ref = ref or tracking_ref(root)
    if not ref:
        return None
    import daw_state
    if not daw_state.ticket_id_ok(ticket):
        return None
    path = "%s/%s.md" % (FOLDER, ticket)
    code, text, _ = _git(root, "cat-file", "-p", "%s:%s" % (ref, path))
    if code != 0:
        return None
    return parse(text + "\n", path)


def load_all(root, tip, broken=None):
    """Every record at `tip`, parsed, by ID: one `cat-file --batch` for the
    lot, never a process per record. Raises `Invalid` naming the file and line,
    or, given a list `broken`, appends that reason to it and skips the record."""
    if not tip:
        return {}
    code, out, err = _git(root, "ls-tree", tip, FOLDER + "/")
    if code != 0:
        raise Failed("git could not list the registry at %s: %s" % (tip, _reason(err, code)))
    blobs = []
    for line in out.splitlines():
        meta, _, path = line.partition("\t")
        parts = meta.split()
        name = os.path.basename(path)
        if len(parts) == 3 and parts[1] == "blob" and name.endswith(".md") \
                and name != "README.md":
            blobs.append((parts[2], path))
    if not blobs:
        return {}
    try:
        r = subprocess.run(["git", "-C", root, "cat-file", "--batch"], capture_output=True,
                           input="".join(sha + "\n" for sha, _ in blobs).encode("ascii"),
                           timeout=TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Failed("git could not read the registry's records: %s" % exc)
    if r.returncode != 0:
        raise Failed("git could not read the registry's records: %s"
                     % _reason(r.stderr.decode("utf-8", "replace"), r.returncode))
    data, at, records = r.stdout, 0, {}
    for sha, path in blobs:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        body = data[end + 1:end + 1 + size]
        at = end + 1 + size + 1
        try:
            records.update(_one(body, path))
        except Invalid as bad:
            if broken is None:
                raise
            broken.append(str(bad))
    return records


def _one(body, path):
    """{ID: record} for one record's bytes at `path`, or `Invalid`."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        raise Invalid("%s: not UTF-8 text" % path)
    rec = parse(text, path)
    if "%s.md" % rec["id"] != os.path.basename(path):
        raise Invalid("%s:1: the record names %s, and its file is %s"
                      % (path, rec["id"], os.path.basename(path)))
    return {rec["id"]: rec}


def _author(root):
    code, out, err = _git(root, "var", "GIT_AUTHOR_IDENT")
    if code != 0 or ">" not in out:
        raise Failed("git has no identity to write the record as (set user.name and "
                     "user.email): %s" % _reason(err, code))
    return out[:out.index(">") + 1]


def _signs(root):
    code, out, _ = _git(root, "config", "--bool", "commit.gpgsign")
    return code == 0 and out == "true"


def _commit(root, tip, files, message):
    """A commit on `tip` (None: an orphan) that adds `files` ({path: text});
    its sha. The checkout and its index are never touched."""
    fd, index = tempfile.mkstemp(prefix="daw-registry-index-")
    os.close(fd)
    os.unlink(index)
    env = {"GIT_INDEX_FILE": index}
    try:
        code, _, err = (_git(root, "read-tree", tip, env=env) if tip
                        else _git(root, "read-tree", "--empty", env=env))
        if code != 0:
            raise Failed("git could not read the registry's tree: %s" % _reason(err, code))
        for path, text in files.items():
            code, blob, err = _git(root, "hash-object", "-w", "--stdin", stdin=text)
            if code != 0:
                raise Failed("git could not store %s: %s" % (path, _reason(err, code)))
            code, _, err = _git(root, "update-index", "--add", "--cacheinfo",
                                "100644,%s,%s" % (blob, path), env=env)
            if code != 0:
                raise Failed("git could not stage %s: %s" % (path, _reason(err, code)))
        code, tree, err = _git(root, "write-tree", env=env)
        if code != 0:
            raise Failed("git could not write the registry's tree: %s" % _reason(err, code))
    finally:
        if os.path.exists(index):
            os.unlink(index)
    argv = ["commit-tree", tree, "-m", message]
    if tip:
        argv += ["-p", tip]
    if _signs(root):
        argv.insert(1, "-S")
    code, sha, err = _git(root, *argv)
    if code != 0:
        raise Failed("git could not make the record's commit: %s" % _reason(err, code))
    return sha


def _push(root, remote, sha):
    """None when it landed, "moved" when the tip moved under it, or git's reason.
    Never forced."""
    code, out, err = _git(root, "push", "--porcelain", remote, "%s:%s" % (sha, REF),
                          timeout=180)
    if code == 0:
        return None
    said = (out + "\n" + err).lower()
    if any(m in said for m in _MOVED):
        return "moved"
    lines = [l for l in out.splitlines() if l.startswith("!")]
    return lines[0].split("\t")[-1].strip() if lines else _reason(err, code)


def ensure(root, remote, ref):
    """The registry branch exists on `remote`: created as an orphan commit
    holding README.md when it is missing. Its tip. Raises `Failed`."""
    tip = fetch(root, remote, ref)
    if tip:
        return tip
    sha = _commit(root, None, {README: README_TEXT}, "daw: the ticket registry")
    why = _push(root, remote, sha)
    if why not in (None, "moved"):
        raise Failed("the registry branch could not be created on `%s`: %s" % (remote, why))
    tip = fetch(root, remote, ref)           # ours, or the clone's that created it first
    if not tip:
        raise Failed("the registry branch was pushed to `%s` and is not there" % remote)
    return tip


# ── `daw new` ────────────────────────────────────────────────────────────────

def id_source(root):
    """`issue` or `counter`, from the organization's config. Raises `Failed`."""
    import daw_config
    import daw_workspace
    try:
        effective = daw_config.build_record(root, "new")["effective"] or {}
    except (daw_config.Invalid, daw_workspace.Unreachable) as why:
        raise Failed("the config cannot be read: %s" % why)
    tickets = effective.get("tickets") or {}
    return tickets.get("id-source", "counter")


def repo_name(root):
    """This repository's row in the table: its name on the forge, else the
    origin URL's last segment."""
    import forge
    code, url, _ = _git(root, "remote", "get-url", "origin")
    remote = forge.parse_remote(url) if code == 0 else None
    if remote:
        return remote["repo"]
    name = re.split(r"[/:\\]", url.rstrip("/"))[-1] if code == 0 and url else ""
    name = name[:-4] if name.lower().endswith(".git") else name
    if not name:
        name = os.path.basename(os.path.abspath(root))
    return name


def _record(root, ticket, tier, title, issue_url, author):
    import daw_receipt
    rec = {"id": ticket, "title": title, "tier": tier, "created-by": author,
           "created": daw_receipt.now_iso(),
           "parts": [{"repo": repo_name(root), "depends": [], "status": "active"}]}
    if issue_url:
        rec["issue"] = issue_url
    return rec


def issue_taken(names, number):
    """The record file among `names` that already holds the issue `number`,
    under any tier's prefix (`FEAT-123.md` for `FIX-123`), else None."""
    for prefix in sorted(set(PREFIX.values())):
        if "%s-%s.md" % (prefix, number) in names:
            return "%s-%s.md" % (prefix, number)
    return None


class _NotPushed(Failed):
    """The record's push was refused, or lost its race on every attempt."""


def _opened_but(opened, why, tier, title):
    """The failure once an issue was opened: it names the issue and the remedy."""
    return Failed("the issue #%s (%s) was opened, and its record could not be written to "
                  "`%s`: %s. Run `daw new --tier %s --title \"%s\" --issue %s` to write its "
                  "record without opening another."
                  % (opened["number"], opened["url"], BRANCH, why, tier, title,
                     opened["number"]))


def new(root, tier, title, issue=None, out=None, err=None, notes=None):
    """Allocate a ticket and push its record; `{"id", "path", "issue"}`.
    `notes` (text, from `/daw-explore`) are written beside it, in the same
    commit: a ticket never exists without them, nor they without it.
    Raises `Failed` with the reason; nothing is ever allocated locally. A
    record that breaks its schema is named on `err` and skipped: it blocks
    nobody's new ticket (its own ID stays taken)."""
    root = os.path.abspath(root)
    if tier == "FREE":
        raise Failed("FREE takes no ticket ID: a FREE request has no record")
    if tier in RETIRED:
        raise Failed(RETIRED[tier])
    if tier not in PREFIX:
        raise Failed("the tier %r is not FEATURE, FIX or QUICK-FIX" % (tier,))
    why = title_problem(title)
    if why:
        raise Failed(why)
    if notes is not None:
        why = notes_problem(notes)
        if why:
            raise Failed(why)
    if issue is not None and not (str(issue).isascii() and str(issue).isdigit()
                                  and int(issue) > 0):
        raise Failed("--issue takes the issue's number, digits only")
    prefix = PREFIX[tier]
    source = "issue" if issue is not None else id_source(root)
    remote, ref = registry(root)
    author = _author(root)                   # a missing git identity fails before anything
    tip = ensure(root, remote, ref)          # reachable, or Failed: before any issue opens
    broken = []
    load_all(root, tip, broken)
    for bad in broken:
        print("daw new: skipped a record that breaks its schema (repair it on `%s`): %s"
              % (BRANCH, bad), file=err or sys.stderr)
    import forge
    opened = None
    if source == "issue":
        home = issue_home(root)              # a family's issues are the workspace's
        if issue is not None:
            got, why = forge.issue_view(home, str(issue))
            if why:
                raise Failed("issue %s could not be read from the forge: %s" % (issue, why))
        else:
            body = "Opened by `daw new` for a %s ticket; its record is `daw/tickets/%s-<n>.md` " \
                   "on the branch `%s`." % (tier, prefix, BRANCH)
            got, why = forge.create_issue(home, title, body)
            if why:
                raise Failed("the forge could not open the issue, so no ID was allocated: %s"
                             % why)
            opened = got
        number, url = got["number"], got["url"]
    else:
        number, url = None, None
    try:
        return _push_record(root, remote, ref, tip, source, prefix, tier, title, number, url,
                            author, notes)
    except (Failed, Invalid) as why:         # any failure once the issue exists names it
        if opened is not None:
            raise _opened_but(opened, str(why), tier, title) from None
        if isinstance(why, _NotPushed):
            raise Failed("the record could not be pushed to `%s`, so no ID was allocated: %s"
                         % (BRANCH, why)) from None
        raise


def _push_record(root, remote, ref, tip, source, prefix, tier, title, number, url, author,
                 notes=None):
    """The retry loop of `new`: the record pushed, `{"id", "path", "issue"}`.
    Raises `Failed` with the bare reason; `new` names the issue it opened."""
    if source == "issue":
        ticket = "%s-%s" % (prefix, number)
        taken = issue_taken(names_at(root, tip), number)
        if taken:
            raise Failed("issue %s already has a record on `%s`, %s" % (number, BRANCH, taken))
    last = None
    for attempt in range(1, ATTEMPTS + 1):
        names = names_at(root, tip)
        if source == "counter":
            ticket = next_id(prefix, names)
        elif issue_taken(names, number):
            raise Failed("%s was given a record by someone else while this one was being pushed"
                         % issue_taken(names, number)[:-3])
        path = "%s/%s.md" % (FOLDER, ticket)
        text = render(_record(root, ticket, tier, title, url, author), path)
        files = {path: text}
        if notes is not None:
            files[notes_path(ticket)] = notes
        sha = _commit(root, tip, files, "daw: %s %s" % (ticket, title))
        last = _push(root, remote, sha)
        if last is None:
            try:
                fetch(root, remote, ref)         # the local ref the gate reads, best effort:
            except Failed:                       # the record landed, whatever this says
                pass
            return {"id": ticket, "path": path, "issue": url}
        if last != "moved":
            break
        tip = fetch(root, remote, ref)
    raise _NotPushed("the remote's tip moved on each of %d attempts" % ATTEMPTS
                     if last == "moved" else "the push was refused: %s" % last)


# ── The Parked column (#109) ─────────────────────────────────────────────────

def set_parked(root, ticket, repo, reason):
    """Show `parked: <reason>` (None: nothing) in this repository's row of the
    ticket's record, committed and pushed the way `daw new` pushes, with the
    same retry when the branch moved. The part keeps its status: parking is
    not one. Returns None when the row says it, else the notice to print;
    never raises for a ticket with no record or a registry out of reach."""
    if reason is not None and not _PARKED.match("parked: %s" % reason):
        return "`%s` is not a reason the record can show" % (reason,)
    try:
        remote, ref = registry(root)
        name = repo or repo_name(root)
        path = "%s/%s.md" % (FOLDER, ticket)
        last = None
        for _ in range(ATTEMPTS):
            tip = fetch(root, remote, ref)
            rec = load(root, ticket, ref) if tip else None
            if rec is None:
                return "%s has no ticket record on `%s`, so no row shows it parked" % (
                    ticket, BRANCH)
            row = next((p for p in rec["parts"] if p["repo"] == name), None)
            if row is None:
                return "the record of %s has no row for %s, so no row shows it parked" % (
                    ticket, name)
            if (row.get("parked") or None) == (reason or None):
                return None
            if reason:
                row["parked"] = reason
            else:
                row.pop("parked", None)
            text = render(rec, path)
            message = ("daw: %s parked: %s" % (ticket, reason) if reason
                       else "daw: %s unparked" % ticket)
            last = _push(root, remote, _commit(root, tip, {path: text}, message))
            if last is None:
                try:
                    fetch(root, remote, ref)
                except Failed:
                    pass
                return None
            if last != "moved":
                break
    except (Failed, Invalid) as why:
        return "the ticket record's row was not updated: %s" % why
    return ("the ticket record's row was not updated: %s"
            % ("the registry moved on each of %d attempts" % ATTEMPTS if last == "moved"
               else "the push was refused: %s" % last))


def main_new(root, tier, title, issue=None, out=None, err=None, notes_file=None):
    """`daw new`: exit 0 with the ID, or 2 with the reason."""
    out = out or sys.stdout
    err = err or sys.stderr
    try:
        notes = None
        if notes_file is not None:
            import daw_explore
            try:
                notes = daw_explore.read_text(notes_file, "--notes")
            except daw_explore.Refused as why:
                raise Failed(str(why))
        got = new(root, tier, title, issue, err=err, notes=notes)
    except (Failed, Invalid) as why:
        print("daw new: %s" % why, file=err)
        return 2
    out.write("%s\n" % got["id"])
    out.write("daw new: %s is recorded at %s on `%s`%s.\n"
              % (got["id"], got["path"], BRANCH,
                 (", issue %s" % got["issue"]) if got["issue"] else ""))
    return 0


def main_notes(root, ticket, out=None, err=None):
    """`daw notes <ID>`: the ticket's notes from `/daw-explore`, fetched from
    the registry so any clone has them. Exit 0 printed · 1 the ticket has no
    notes · 2 refused (the reason on stderr)."""
    out = out or sys.stdout
    err = err or sys.stderr
    if not _ID.match(ticket or ""):
        print("daw notes: `%s` is not a ticket ID (FEAT-, FIX- or DISC- and a number)"
              % (ticket,), file=err)
        return 2
    root = os.path.abspath(root)
    try:
        remote, ref = registry(root)
    except Failed as why:
        print("daw notes: %s" % why, file=err)
        return 2
    try:
        fetch(root, remote, ref)
    except Failed as why:                    # offline: what this clone fetched last
        print("daw notes: the registry could not be fetched (%s); reading the last copy "
              "fetched here" % why, file=err)
    text = load_notes(root, ticket, ref)
    if text is None:
        out.write("daw notes: %s has no notes on `%s`.\n" % (ticket, BRANCH))
        return 1
    out.write(text)
    return 0
