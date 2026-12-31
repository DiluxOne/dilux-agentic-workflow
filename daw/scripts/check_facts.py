#!/usr/bin/env python3
"""Check a text's facts about the code against the checkout's `HEAD` commit.

`validate_spec.py` judges a Spec's form and its coverage of the PRD, and
nothing compared what a Spec says of the code with the code. A Spec that quotes
a line that is not there, or says nobody calls something that three files call,
is written, reviewed and implemented on a claim nobody read. This reads one
Markdown section of a text (`Facts about the code` by default), and checks each
fact it states against the files of `HEAD`:

    python3 check_facts.py --text spec.md --checkout . [--section <title>] [--json]

Three kinds of fact, each with an ID and what rests on it:

- `quote`: a file, a line (a hint) and the text there. `confirmed` at its
  line, `moved` (and passing) when the text is once in the file at another.
- `absent`: a text that appears nowhere in some paths, and a control search
  that must match there, so a search that looks nowhere cannot pass. A pass
  says "this text does not appear in <paths>", never "nobody does this".
- `writers`: a search, where to look, and the full list of files that match.

Every search is literal text, line by line, never a regular expression.
Assumptions are listed beside the facts with a state: `confirmed` (citing a
fact), `false` or `unverified`; a false one is reported as `A-FALSE` and never
changes the verdict.

It reads the blobs of `HEAD` through `git ls-tree` and `git cat-file`, never
the working tree (an uncommitted change would confirm a fact the commit does
not hold), resolves every path in that listing only, never on disk, and never
follows a link or a submodule. A searched text that looks like a credential is
refused before anything is matched, and no searched text is ever printed.

Standard library only, no import from DAW, no network, writes nothing: the
engine can copy this file alone. That is why it starts `git` by itself, the one
script beside `ask.py` that does (#236), and keeps its rule: a question that
could not be asked raises, and never reads as an empty answer.

Exit 0: every fact holds. 1: at least one does not. 2: it could not check
(the section, the form, a path, a credential, `git`), which is never a pass.
"""
import argparse
import json
import os
import re
import subprocess
import sys

FORMAT = 1
DEFAULT_SECTION = "Facts about the code"
MAX_QUOTE = 200
MAX_PATH = 4096
BINARY_PROBE = 8000

KINDS = ("quote", "absent", "writers")
KEYS = {
    "quote": ("file", "line", "text"),
    "absent": ("text", "in", "control"),
    "writers": ("search", "in", "files"),
}
TEXT_KEYS = ("text", "control", "search")
ASSUMPTION_STATES = ("confirmed", "false", "unverified")

# The codes that mean "could not check": exit 2 whatever else holds.
UNCHECKED = ("E-SECTION", "E-FORMAT", "E-ID", "E-PATH", "E-QUOTE", "E-SECRET", "E-ASSUMPTION")

REGULAR = ("100644", "100755")
LINK = "120000"
SUBMODULE = "160000"

FACT_ID = re.compile(r"^FACT-\d{2,}$")
ASSUME_ID = re.compile(r"^ASSUME-\d{2,}$")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
BULLET = re.compile(r"^[-*][ \t]+(\S+)(.*)$")
KEY_LINE = re.compile(r"^[ \t]+([A-Za-z_]+):[ \t]*(.*?)[ \t]*$")
FACT_HEAD = re.compile(r"^[ \t]+(\S+)[ \t]+supports:[ \t]*(.*?)[ \t]*$")
ASSUME_HEAD = re.compile(r"^[ \t]+(\S+)(?:[ \t]+fact:[ \t]*(\S+))?[ \t]+supports:[ \t]*(.*?)[ \t]*$")
SUPPORT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

# The shapes of a credential. A searched text that matches one is refused
# before anything is matched, and is never printed.
SECRET_SHAPES = tuple(re.compile(p) for p in (
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY",
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    r"\bgh[posu]_[A-Za-z0-9]{16,}",
    r"\bgithub_pat_[A-Za-z0-9_]{16,}",
    r"\bglpat-[A-Za-z0-9_-]{16,}",
    r"\bxox[abprs]-[A-Za-z0-9-]{8,}",
    r"\b(?:sk-|sk_live_|rk_live_)[A-Za-z0-9_-]{16,}",
    r"\bAIza[0-9A-Za-z_-]{30,}",
    r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.",
    r"(?i)\bauthorization\s*:\s*(?:bearer|basic)\b",
    r"(?i)(?:password|passwd|secret|token|api[_-]?key)[\"']?\s*[=:]\s*[\"']?[^\s\"']{8,}",
    r"(?=[A-Za-z0-9+/]*[0-9])[A-Za-z0-9+/]{32,}",
))


def looks_like_credential(value):
    return any(shape.search(value) for shape in SECRET_SHAPES)


class Report:
    """What a run found: the facts, the assumptions and the errors."""

    def __init__(self):
        self.commit = None
        self.facts = []
        self.assumptions = []
        self.errors = []

    def error(self, code, item_id, line, message):
        self.errors.append({"code": code, "id": item_id, "line": line, "message": message})

    def exit_code(self):
        if any(e["code"] in UNCHECKED for e in self.errors):
            return 2
        if self.commit is None:
            return 2
        if any(f["state"] == "unverified" for f in self.facts):
            return 2
        if any(f["state"] == "refuted" for f in self.facts):
            return 1
        return 0

    def as_dict(self):
        facts = [{k: f[k] for k in ("id", "kind", "supports", "state", "found", "code")}
                 for f in self.facts]
        assumptions = [{k: a[k] for k in ("id", "state", "fact", "supports", "code")}
                       for a in self.assumptions]
        return {"format": FORMAT, "commit": self.commit, "ok": self.exit_code() == 0,
                "facts": facts, "assumptions": assumptions, "errors": self.errors}


# ── Reading the section ─────────────────────────────────────────────────────

def find_section(lines, title):
    """The lines of the section titled `title`, as (line number, text) pairs,
    or None and a message. A heading inside a fenced block is no heading."""
    starts, fence = [], None
    headings = []
    for i, line in enumerate(lines):
        m = FENCE.match(line)
        if m:
            mark = m.group(1)
            if fence is None:
                fence = mark[0]
            elif mark[0] == fence:
                fence = None
            continue
        if fence is not None:
            continue
        h = HEADING.match(line)
        if h:
            headings.append((i, len(h.group(1)), h.group(2).rstrip("#").strip()))
    for i, level, text in headings:
        if text == title.strip():
            starts.append((i, level))
    if not starts:
        return None, "the text has no heading `%s`" % title.strip()
    if len(starts) > 1:
        return None, "the text has %d headings `%s`" % (len(starts), title.strip())
    start, level = starts[0]
    end = len(lines)
    for i, lv, _ in headings:
        if i > start and lv <= level:
            end = i
            break
    return [(n + 1, lines[n]) for n in range(start + 1, end)], None


def split_items(body):
    """Top-level bullets, each with its indented `key: value` lines."""
    items, current = [], None
    for number, line in body:
        if not line.strip():
            continue
        b = BULLET.match(line)
        if b:
            current = {"line": number, "token": b.group(1), "rest": b.group(2), "keys": []}
            items.append(current)
            continue
        if line[:1] in (" ", "\t") and current is not None:
            current["keys"].append((number, line))
            continue
        current = None
    return items


def parse_list(value):
    return [v.strip().strip("`").strip() for v in value.split(",")]


def unquote(value):
    """A text value is written in backticks; None when it is not."""
    if len(value) >= 2 and value.startswith("`") and value.endswith("`"):
        return value[1:-1]
    return None


def valid_path(path):
    if not path or "\x00" in path or "\\" in path:
        return False
    if len(path.encode("utf-8", "surrogateescape")) > MAX_PATH:
        return False
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def parse_supports(raw):
    supports = parse_list(raw) if raw.strip() else []
    if not supports or not all(SUPPORT.match(s) for s in supports):
        return None
    return supports


def parse(body, report):
    """Facts and assumptions from the section's lines. Each problem is an error
    in `report`; a fact whose form is wrong is still listed, unchecked."""
    seen = set()
    facts, assumptions = [], []
    for item in split_items(body):
        token, line = item["token"], item["line"]
        is_fact, is_assume = FACT_ID.match(token), ASSUME_ID.match(token)
        if not is_fact and not is_assume:
            report.error("E-ID", None, line, "the item's ID is neither FACT-NN nor ASSUME-NN")
            continue
        if token in seen:
            report.error("E-ID", token, line, "%s is written twice in the section" % token)
            continue
        seen.add(token)
        values, bad = {}, None
        for number, raw in item["keys"]:
            k = KEY_LINE.match(raw)
            if not k:
                bad = bad or "line %d is not a `key: value` line" % number
                continue
            key = k.group(1)
            if key in values:
                bad = bad or "`%s` is written twice" % key
                continue
            values[key] = k.group(2)
        if is_fact:
            parse_fact(token, item, values, bad, report, facts)
        else:
            parse_assumption(token, item, values, bad, report, assumptions)
    return facts, assumptions


def parse_fact(fid, item, values, bad, report, facts):
    line = item["line"]
    head = FACT_HEAD.match(item["rest"])
    kind = head.group(1) if head else (item["rest"].split() or [""])[0]
    if kind not in KINDS:
        report.error("E-FORMAT", fid, line, "%s: the kind is not one of %s" % (fid, ", ".join(KINDS)))
        return
    supports = parse_supports(head.group(2)) if head else None
    fact = {"id": fid, "kind": kind, "supports": supports or [], "state": "unverified",
            "found": [], "code": None, "line": line, "values": {}}
    facts.append(fact)

    def refuse(code, message):
        fact["code"] = fact["code"] or code
        report.error(code, fid, line, "%s: %s" % (fid, message))

    if supports is None:
        refuse("E-FORMAT", "`supports:` is missing or names nothing")
    if bad:
        refuse("E-FORMAT", bad)
    wanted = KEYS[kind]
    for key in sorted(set(values) - set(wanted)):
        refuse("E-FORMAT", "`%s` is not a key of a %s" % (key, kind))
    for key in wanted:
        if key not in values:
            refuse("E-FORMAT", "`%s` is missing" % key)
    if fact["code"]:
        return
    out = fact["values"]
    # The credential first: a refused value is never matched, measured or printed.
    for key in TEXT_KEYS:
        if key in values:
            text = unquote(values[key])
            if text is None:
                refuse("E-FORMAT", "`%s` is not written in backticks" % key)
                continue
            if looks_like_credential(text):
                refuse("E-SECRET", "`%s` looks like a credential, refused unread" % key)
                continue
            if not text or len(text) > MAX_QUOTE or "\n" in text or "\r" in text:
                refuse("E-QUOTE", "`%s` is not one line of 1 to %d characters" % (key, MAX_QUOTE))
                continue
            out[key] = text
    if "line" in values:
        if re.match(r"^[1-9][0-9]*$", values["line"]):
            out["line"] = int(values["line"])
        else:
            refuse("E-FORMAT", "`line` is not a positive integer")
    if "file" in values:
        path = values["file"].strip("`")
        if valid_path(path):
            out["file"] = path
        else:
            refuse("E-PATH", "`file` is not a relative path inside the checkout")
    for key in ("in", "files"):
        if key in values:
            paths = []
            for entry in parse_list(values[key]):
                path = entry[:-1] if key == "in" and entry.endswith("/") else entry
                if not valid_path(path):
                    refuse("E-PATH", "an entry of `%s` is not a relative path inside the checkout" % key)
                    paths = None
                    break
                if path not in paths:
                    paths.append(path)
            if paths is not None:
                out[key] = paths


def parse_assumption(aid, item, values, bad, report, assumptions):
    line = item["line"]
    head = ASSUME_HEAD.match(item["rest"])
    state = head.group(1) if head else (item["rest"].split() or [""])[0]
    cited = head.group(2) if head else None
    supports = parse_supports(head.group(3)) if head else None
    assumption = {"id": aid, "written": state, "state": state if state in ASSUMPTION_STATES
                  else "unverified", "fact": cited, "supports": supports or [], "code": None,
                  "line": line}
    assumptions.append(assumption)

    def refuse(code, message):
        assumption["code"] = assumption["code"] or code
        report.error(code, aid, line, "%s: %s" % (aid, message))

    if supports is None:
        refuse("E-FORMAT", "`supports:` is missing or names nothing")
    if bad:
        refuse("E-FORMAT", bad)
    for key in sorted(set(values) - {"text"}):
        refuse("E-FORMAT", "`%s` is not a key of an assumption" % key)
    if "text" not in values:
        refuse("E-FORMAT", "`text` is missing")
    else:
        text = unquote(values["text"])
        if text is None:
            refuse("E-FORMAT", "`text` is not written in backticks")
        elif looks_like_credential(text):
            refuse("E-SECRET", "`text` looks like a credential, refused unread")
    if state not in ASSUMPTION_STATES:
        refuse("E-ASSUMPTION", "the state is not one of %s" % ", ".join(ASSUMPTION_STATES))
    elif state == "confirmed" and not cited:
        refuse("E-ASSUMPTION", "a confirmed assumption cites no fact (`fact: FACT-NN`)")
    elif state != "confirmed" and cited:
        refuse("E-ASSUMPTION", "a %s assumption cites a fact; only a confirmed one does" % state)


# ── Reading HEAD ────────────────────────────────────────────────────────────

def git_env():
    """git with no config but the repository's, no pager, no prompt."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_PAGER="cat",
               PAGER="cat", GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    return env


class CouldNotRead(Exception):
    """git could not be asked: the question, why, and how to go on."""


NO_REPOSITORY = "fatal: not a git repository (or any"
GIT_SECONDS = 120


def git(checkout, args, stdin=None, no=()):
    """What git prints, as bytes; None for its "no": an exit in `no`, or a
    folder that is not in a repository. Raises `CouldNotRead` for the rest."""
    why = None
    try:
        r = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", checkout, *args],
                           input=stdin, capture_output=True, env=git_env(), timeout=GIT_SECONDS,
                           **({"stdin": subprocess.DEVNULL} if stdin is None else {}))
    except FileNotFoundError:
        why = "git is not installed"
    except subprocess.TimeoutExpired:
        why = "it did not finish in %d s" % GIT_SECONDS
    except (OSError, subprocess.SubprocessError) as exc:
        why = "it could not start (%s)" % type(exc).__name__
    if why is None:
        if r.returncode == 0:
            return r.stdout
        said = r.stderr.decode("utf-8", "replace").strip().splitlines()
        said = next((l for l in said if l.startswith(("fatal:", "error:"))), "".join(said[:1]))
        broken = os.path.lexists(os.path.join(checkout, ".git"))
        if (r.returncode in no and not said) or (said.startswith(NO_REPOSITORY) and not broken):
            return None
        why = "".join(c for c in said if c.isprintable())[:300] or "it exited %d" % r.returncode
    raise CouldNotRead("`git %s` could not be asked: %s. Run it in your own terminal, in %s, until "
                       "it answers, then try again"
                       % (" ".join(args[:2]), why.rstrip("."), os.path.abspath(checkout)))


def read_head(checkout):
    """(commit, {path: (mode, oid)}) of the checkout's HEAD, or (None, why)."""
    if not os.path.isdir(checkout):
        return None, "--checkout is not a directory"
    try:
        top = git(checkout, ["rev-parse", "--show-toplevel"])
        if top is None:
            return None, "--checkout is not a git work tree"
        here = os.path.realpath(checkout)
        if os.path.realpath(top.decode("utf-8", "surrogateescape").strip()) != here:
            return None, "--checkout is not the top of its git work tree"
        head = git(checkout, ["rev-parse", "--verify", "--quiet", "HEAD"], no=(1,))
        if head is None:
            return None, "the checkout has no HEAD commit"
        commit = head.decode("ascii").strip()
        return commit, read_tree(checkout, commit)
    except CouldNotRead as why:
        return None, "git could not read the checkout: %s" % why
    except (OSError, UnicodeDecodeError):
        return None, "git could not read the checkout"


def read_tree(checkout, commit):
    """{path: (mode, oid)} of a commit's whole tree. Raises `CouldNotRead`."""
    entries = {}
    for record in (git(checkout, ["ls-tree", "-r", "-z", "--full-tree", commit]) or b"").split(b"\x00"):
        if not record:
            continue
        meta, _, name = record.partition(b"\t")
        mode, _, rest = meta.partition(b" ")
        _, _, oid = rest.partition(b" ")
        entries[name.decode("utf-8", "surrogateescape")] = (mode.decode(), oid.decode())
    return entries


def read_blobs(checkout, oids):
    """{oid: bytes} for the blob IDs of the listing, through one `cat-file`."""
    oids = sorted(set(oids))
    if not oids:
        return {}
    out = git(checkout, ["cat-file", "--batch"], stdin=("\n".join(oids) + "\n").encode()) or b""
    pos, blobs = 0, {}
    for oid in oids:
        nl = out.index(b"\n", pos)
        header = out[pos:nl].split(b" ")
        if len(header) != 3 or header[1] != b"blob":
            raise OSError("git cat-file answered something other than a blob")
        size = int(header[2])
        blobs[oid] = out[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return blobs


# ── Resolving paths in the listing ──────────────────────────────────────────

def through_link(path, entries):
    """True when the path, or a directory above it, is a link or a submodule."""
    parts = path.split("/")
    for n in range(1, len(parts) + 1):
        entry = entries.get("/".join(parts[:n]))
        if entry and entry[0] in (LINK, SUBMODULE):
            return True
    return False


def resolve(paths, entries, skipped):
    """The regular files under `paths` in HEAD: (files, problem). A problem is
    (code, message); links and submodules under a directory are skipped and
    named in `skipped`."""
    files = []
    for path in paths:
        if through_link(path, entries):
            return None, ("E-PATH", "%s is or goes through a link or a submodule" % path)
        if path in entries:
            files.append(path)
            continue
        under = sorted(p for p in entries if p.startswith(path + "/"))
        if not under:
            return None, ("E-NO-FILE", "%s is not in HEAD" % path)
        for p in under:
            mode = entries[p][0]
            if mode in REGULAR:
                files.append(p)
            else:
                skipped[p] = "a link" if mode == LINK else "a submodule"
    return sorted(set(files)), None


def lines_of(path, entries, blobs, skipped):
    """The lines of a regular blob, or None when it is binary (and skipped)."""
    data = blobs[entries[path][1]]
    if b"\x00" in data[:BINARY_PROBE]:
        skipped[path] = "binary"
        return None
    lines = data.decode("utf-8", "surrogateescape").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def hits(text, files, entries, blobs, skipped):
    out = []
    for path in files:
        lines = lines_of(path, entries, blobs, skipped)
        for n, line in enumerate(lines or [], 1):
            if text in line:
                out.append({"file": path, "line": n})
    return out


# ── Checking ────────────────────────────────────────────────────────────────

def fact_paths(fact):
    v = fact["values"]
    if fact["kind"] == "quote":
        return [v["file"]]
    return list(v["in"])


def check(facts, entries, blobs, report):
    for fact in facts:
        if fact["state"] != "checking":
            continue
        v, fid, line = fact["values"], fact["id"], fact["line"]
        skipped = fact.setdefault("skipped", {})

        def refute(code, message):
            fact["state"] = "refuted"
            fact["code"] = fact["code"] or code
            report.error(code, fid, line, "%s: %s" % (fid, message))

        if fact["kind"] == "quote":
            path = v["file"]
            if path not in entries or entries[path][0] not in REGULAR:
                refute("E-NO-FILE", "%s is not a regular file in HEAD" % path)
                continue
            lines = lines_of(path, entries, blobs, skipped)
            if lines is None:
                refute("E-NO-FILE", "%s is binary, never read" % path)
                continue
            at = v["line"]
            if at <= len(lines) and v["text"] in lines[at - 1]:
                fact["state"] = "confirmed"
                fact["found"] = [{"file": path, "line": at}]
                continue
            found = hits(v["text"], [path], entries, blobs, skipped)
            fact["found"] = found
            if len(found) == 1:
                fact["state"] = "moved"
            elif not found:
                refute("E-NO-TEXT", "the text is not in %s" % path)
            else:
                refute("E-AMBIGUOUS", "the text is not at line %d of %s, and is at %d other lines"
                       % (at, path, len(found)))
            continue

        files = fact["files"]
        if fact["kind"] == "absent":
            found = hits(v["text"], files, entries, blobs, skipped)
            control = hits(v["control"], files, entries, blobs, skipped)
            fact["found"] = found
            if found:
                refute("E-FOUND", "the text appears at %s" % ", ".join(
                    "%s:%d" % (h["file"], h["line"]) for h in found))
            if not control:
                refute("E-CONTROL", "the control search matches nothing in %s, so the search "
                       "proves nothing" % ", ".join(v["in"]))
            if fact["code"] is None:
                fact["state"] = "confirmed"
            continue

        found = hits(v["search"], files, entries, blobs, skipped)
        fact["found"] = found
        matched = {h["file"] for h in found}
        listed = set(v["files"])
        missing, extra = sorted(matched - listed), sorted(listed - matched)
        if missing or extra:
            parts = []
            if missing:
                parts.append("matches, but the list misses it: %s" % ", ".join(missing))
            if extra:
                parts.append("listed, but no line of it under %s matches: %s"
                             % (", ".join(v["in"]), ", ".join(extra)))
            refute("E-WRITERS", "; ".join(parts))
        else:
            fact["state"] = "confirmed"


def judge_assumptions(assumptions, facts, report):
    by_id = {f["id"]: f for f in facts}
    for a in assumptions:
        if a["code"]:
            continue
        if a["state"] == "false":
            a["code"] = "A-FALSE"
            report.error("A-FALSE", a["id"], a["line"], "%s: written as false" % a["id"])
        elif a["state"] == "confirmed":
            cited = by_id.get(a["fact"])
            if cited is None:
                a["state"] = "unverified"
                a["code"] = "E-ASSUMPTION"
                report.error("E-ASSUMPTION", a["id"], a["line"],
                             "%s: cites %s, which is not a fact of the section" % (a["id"], a["fact"]))
            elif cited["state"] == "refuted":
                a["state"] = "false"
                a["code"] = "A-FALSE"
                report.error("A-FALSE", a["id"], a["line"],
                             "%s: the fact it cites, %s, does not hold" % (a["id"], a["fact"]))
            elif cited["state"] == "unverified":
                a["state"] = "unverified"


def run(text_path, checkout, title):
    report = Report()
    try:
        with open(text_path, encoding="utf-8") as fh:
            lines = fh.read().split("\n")
    except (OSError, UnicodeDecodeError):
        report.error("E-SECTION", None, None, "the text cannot be read as UTF-8")
        return report
    body, why = find_section(lines, title)
    if body is None:
        report.error("E-SECTION", None, None, why)
        return report
    facts, assumptions = parse(body, report)
    report.facts, report.assumptions = facts, assumptions
    if not facts and not assumptions:
        report.error("E-SECTION", None, None, "the section `%s` states no fact and no assumption"
                     % title.strip())
        return report
    commit, entries = read_head(checkout)
    if commit is None:
        report.error("E-PATH", None, None, entries)
        judge_assumptions(assumptions, facts, report)
        return report
    report.commit = commit
    if not any(e["code"] in UNCHECKED for e in report.errors):
        needed = []
        for fact in facts:
            fact["skipped"] = {}
            files, problem = resolve(fact_paths(fact), entries, fact["skipped"])
            if problem:
                code, message = problem
                fact["code"] = code
                if code == "E-NO-FILE":
                    fact["state"] = "refuted"
                report.error(code, fact["id"], fact["line"], "%s: %s" % (fact["id"], message))
                continue
            if fact["kind"] == "writers":
                for path in fact["values"]["files"]:
                    if through_link(path, entries):
                        fact["code"] = "E-PATH"
                        report.error("E-PATH", fact["id"], fact["line"], "%s: %s is or goes "
                                     "through a link or a submodule" % (fact["id"], path))
                        break
                if fact["code"]:
                    continue
            fact["files"] = files
            fact["state"] = "checking"
            needed.extend(entries[p][1] for p in files if entries[p][0] in REGULAR)
        try:
            blobs = read_blobs(checkout, needed)
        except (OSError, ValueError, CouldNotRead) as exc:
            report.error("E-PATH", None, None, "git could not read the blobs of HEAD%s"
                         % (": %s" % exc if isinstance(exc, CouldNotRead) else ""))
            for fact in facts:
                if fact["state"] == "checking":
                    fact["state"] = "unverified"
            return report
        check(facts, entries, blobs, report)
    judge_assumptions(assumptions, facts, report)
    return report


def render(report):
    out = ["commit %s" % (report.commit or "(not read)")]
    for f in report.facts:
        if f["state"] == "confirmed" and f["kind"] == "absent":
            what = "this text does not appear in %s" % ", ".join(f["values"]["in"])
        elif f["found"] and f["kind"] == "quote":
            what = ", ".join("%s:%d" % (h["file"], h["line"]) for h in f["found"])
        elif f["kind"] == "writers" and f["state"] == "confirmed":
            what = "the files that match are the ones listed"
        else:
            what = f["code"] or ""
        line = "%s %s %s%s: %s" % (f["id"], f["kind"], f["state"],
                                   " " + f["code"] if f["code"] and what != f["code"] else "", what)
        skipped = f.get("skipped") or {}
        if skipped:
            line += " (not searched: %s)" % ", ".join(
                "%s, %s" % (p, why) for p, why in sorted(skipped.items()))
        out.append(line)
    for a in report.assumptions:
        out.append("%s assumption %s%s%s" % (a["id"], a["state"],
                                              " (%s)" % a["fact"] if a["fact"] else "",
                                              " %s" % a["code"] if a["code"] else ""))
    for e in report.errors:
        out.append("%s %s" % (e["code"], e["message"]))
    rc = report.exit_code()
    out.append({0: "ok: every fact holds", 1: "not ok: a fact does not hold",
                2: "not ok: could not check"}[rc])
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check a text's facts about the code against HEAD.")
    ap.add_argument("--text", required=True, help="the Markdown file that states the facts")
    ap.add_argument("--checkout", required=True, help="the top of the git work tree to check")
    ap.add_argument("--section", default=DEFAULT_SECTION, help="the heading to read, at any level")
    ap.add_argument("--json", action="store_true", help="print the report as one JSON object")
    args = ap.parse_args(argv)
    try:
        report = run(args.text, args.checkout, args.section)
        out = json.dumps(report.as_dict(), sort_keys=True, indent=2) if args.json else render(report)
        print(out)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, it was not a pass
        # Only the exception's type: its message may carry a searched text.
        sys.stderr.write("check_facts: could not check (%s)\n" % type(exc).__name__)
        return 2
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
