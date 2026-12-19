#!/usr/bin/env python3
"""The family file, `families.yml`: one format, one reader (#151).

Membership used to have two parsers that disagreed (`daw_workspace.declared`
refused a repository with two `## Repo family` sections, and
`family_catalog.family_section` took the first and said nothing). This is the
one reader of the file that replaces them, and `docs/FAMILY-FORMAT.md` is its
contract:

    version: 1
    tickets: acme/factory      # optional: the repository that holds this file, by default
    families:
      shop:
        description: Catalogue and checkout
        repos: [shop-api, shop-web]

    python3 families.py [--holder SLUG] FILE|-

It prints the normalised JSON and exits 0, or prints `{"errors": [...]}`, each
with its code and line, and exits 1. It exits 2 when it cannot read the file or
its arguments. One file, the standard library only, no network, nothing read
but the file it is given and no import from DAW: it runs copied alone to an
empty directory, and gives the same answer there.

It does not decide who the holder is. `--holder` comes from the caller, which
takes it from the forge; a file can name a holder only through `tickets`, and
the caller has to check that against where the file came from.
"""
import argparse
import json
import re
import sys

VERSION = 1
# The limit daw_config.MAX_BYTES uses: far above any family file.
MAX_BYTES = 64 * 1024
# A family's name: the same shape as a key of the YAML subset.
FAMILY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
# One part of a repository's name: the `_PART` rule of daw_workspace.
PART = re.compile(r"^[A-Za-z0-9._-]+$")
TOP_KEYS = ("version", "tickets", "families")
FAMILY_KEYS = ("description", "repos", "tickets")
CODES = ("unknown-version", "not-yaml-subset", "unknown-key", "bad-name",
         "duplicate-repo", "bad-shape")
NO_HOLDER = "say the holder with --holder or a full `tickets`"

# ── The YAML subset DAW already reads ─────────────────────────────────────────
# Copied from daw/scripts/daw_config.py (`KEY`, `MAX_DEPTH`, `_scalar`, `_flow`,
# `_value`, `_empty`, `_parse`), because this reader imports nothing from DAW.
# tests/test_families.py runs both on the same inputs and requires them to
# agree, so a change made to one and not the other fails the suite.

KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
MAX_DEPTH = 4


class Invalid(ValueError):
    """The text is not the YAML subset this reader reads."""


def _scalar(raw, lineno):
    """One value: a quoted string, an integer, true or false, or a bare word."""
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        quote = raw[0]
        end = raw.find(quote, 1)
        if end == -1:
            raise Invalid("line %d: the quote is never closed" % lineno)
        rest = raw[end + 1:].strip()
        if rest and not rest.startswith("#"):
            raise Invalid("line %d: text after the closing quote" % lineno)
        return raw[1:end]
    raw = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    if not raw:
        raise Invalid("line %d: a key with no value" % lineno)
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if raw in ("true", "false"):
        return raw == "true"
    if raw[0] in "&*!|>[{-@`%":
        raise Invalid("line %d: `%s` is YAML this reader does not read (anchors, aliases, "
                      "tags, block scalars, flow mappings); write a plain value" % (lineno, raw))
    return raw


def _flow(raw, lineno):
    """A flow list of scalars, `[a, "b, c", 3]`, and nothing after it but a comment."""
    items, buf, quote, i = [], "", None, 1
    while i < len(raw):
        ch = raw[i]
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif ch in "'\"":
            buf += ch
            quote = ch
        elif ch in "[{":
            raise Invalid("line %d: a list of anything other than scalars is not read" % lineno)
        elif ch == ",":
            items.append(buf)
            buf = ""
        elif ch == "]":
            rest = raw[i + 1:].strip()
            if rest and not rest.startswith("#"):
                raise Invalid("line %d: text after the closing `]`" % lineno)
            if buf.strip() or items:
                items.append(buf)
            for item in items:
                if not item.strip():
                    raise Invalid("line %d: an empty item in the list" % lineno)
            return [_scalar(item, lineno) for item in items]
        else:
            buf += ch
        i += 1
    raise Invalid("line %d: the list is never closed" % lineno)


def _value(raw, lineno):
    raw = raw.strip()
    return _flow(raw, lineno) if raw.startswith("[") else _scalar(raw, lineno)


def _empty(raw):
    raw = raw.strip()
    return not raw or raw.startswith("#")


def _parse(text):
    """The mapping `text` writes, and the line of each dotted key in it.

    A line parser over indentation, with no recursion over the input and no
    alias to expand: nested mappings up to MAX_DEPTH keys deep, lists of
    scalars (block `- item`, flow `[a, b]`), and nothing else.
    """
    root, lines = {}, {}
    # Each frame: [indent, container, dotted prefix, depth of its keys]. A list
    # frame holds a list; `compact` marks one written at its key's own indent.
    stack = [[0, root, "", 1, False]]
    pending = None  # (key, parent mapping, indent, line, depth, dotted)
    seen = ended = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        lead = line[:len(line) - len(line.lstrip(" \t"))]
        if "\t" in lead:
            raise Invalid("line %d: a tab in the indentation; indent with spaces" % lineno)
        body = line.strip()
        if body.startswith("#"):
            continue
        if line.rstrip() in ("---", "..."):
            if seen and line.rstrip() == "---":
                raise Invalid("line %d: a second document; one file holds one" % lineno)
            ended = ended or (seen and line.rstrip() == "...")
            continue
        if ended:
            raise Invalid("line %d: text after the end of the document (`...`)" % lineno)
        seen = True
        indent = len(lead)
        item = body == "-" or body.startswith("- ")
        if pending is not None:
            key, parent, pindent, pline, depth, dotted = pending
            if indent > pindent or (indent == pindent and item):
                if item:
                    block = []
                    stack.append([indent, block, dotted, depth, indent == pindent])
                else:
                    if depth + 1 > MAX_DEPTH:
                        raise Invalid("line %d: nested deeper than four levels" % lineno)
                    block = {}
                    stack.append([indent, block, dotted + ".", depth + 1, False])
                parent[key] = block
                pending = None
            else:
                raise Invalid("line %d: `%s` has no value" % (pline, key))
        while len(stack) > 1 and (indent < stack[-1][0]
                                  or (stack[-1][4] and indent == stack[-1][0] and not item)):
            stack.pop()
        frame = stack[-1]
        if indent != frame[0]:
            raise Invalid("line %d: the indentation does not match any level above it" % lineno)
        container = frame[1]
        if isinstance(container, list):
            if not item:
                raise Invalid("line %d: expected a list item, `- value`" % lineno)
            raw = body[1:].strip()
            if (_empty(raw) or raw[0] in "[{-"
                    or re.match(r"^[A-Za-z][A-Za-z0-9_-]*:(\s|$)", raw)):
                raise Invalid("line %d: a list of anything other than scalars is not read"
                              % lineno)
            container.append(_scalar(raw, lineno))
            continue
        if item:
            raise Invalid("line %d: a list item where `key: value` was expected" % lineno)
        key, sep, rest = body.partition(":")
        key = key.strip()
        if not sep or not KEY.match(key):
            raise Invalid("line %d: expected `key: value`" % lineno)
        if key in container:
            raise Invalid("line %d: `%s%s` is written twice" % (lineno, frame[2], key))
        lines[frame[2] + key] = lineno
        if _empty(rest):
            container[key] = None
            pending = (key, container, indent, lineno, frame[3], frame[2] + key)
            continue
        container[key] = _value(rest, lineno)
    if pending is not None:
        raise Invalid("line %d: `%s` has no value" % (pending[3], pending[0]))
    return root, lines


# ── The family file ───────────────────────────────────────────────────────────


def _error(code, line, message, **extra):
    out = {"code": code, "line": line, "message": message}
    out.update(extra)
    return out


def _version(text):
    """The error of the file's version, or None when it is 1 or not written.

    Read before anything else is parsed, from the first top-level `version:`
    line, so a file of another version is refused for its version and never for
    being badly written as a version 1 file."""
    for lineno, line in enumerate(text.splitlines(), 1):
        m = re.match(r"^version\s*:(.*)$", line)
        if not m:
            continue
        try:
            value = _value(m.group(1), lineno) if not _empty(m.group(1)) else None
        except Invalid:
            value = None
        # `true` is an int to Python, and is not version 1.
        if type(value) is int and value == VERSION:
            return None
        return _error("unknown-version", lineno,
                      "version %s is not one this reader knows; it reads version %d"
                      % (m.group(1).split("#")[0].strip() or "(empty)", VERSION))
    return None


def _bad_family_name(text, lineno):
    """Is line `lineno`, which the parser refused, a family's name that is
    not a name? Its key sits right under the top-level `families:`."""
    rows = text.splitlines()
    if not 0 < lineno <= len(rows):
        return None
    m = re.match(r"^( +)([^\s:#'\"][^\s:]*)\s*:(\s|$)", rows[lineno - 1])
    if not m or FAMILY.match(m.group(2)):
        return None
    indent = len(m.group(1))
    for above in reversed(rows[:lineno - 1]):
        if _empty(above):
            continue
        if len(above) - len(above.lstrip(" ")) < indent:
            if re.match(r"^families\s*:\s*(#.*)?$", above):
                return m.group(2)
            return None
    return None


def _parts(name):
    """The parts of a repository's name, or None when one of them is not a part."""
    parts = name.split("/")
    for part in parts:
        if not PART.match(part) or part.startswith("-") or part in (".", ".."):
            return None
    return parts


def _holder_parts(holder):
    parts = _parts(holder) if isinstance(holder, str) else None
    return parts if parts and len(parts) in (2, 3) else None


def _item_lines(rows, key_line, count):
    """The line of each item of a block list whose key is on `key_line`: the
    parser accepted it, so the next `count` lines that are not blank or a
    comment are its items, in order. A flow list's items are all on its key's
    line. `rows` are the file's lines, split once for the whole file."""
    if re.search(r":\s*\[", rows[key_line - 1]):
        return [key_line] * count
    out = []
    for lineno in range(key_line + 1, len(rows) + 1):
        if len(out) == count:
            break
        if not _empty(rows[lineno - 1]):
            out.append(lineno)
    return out + [key_line] * (count - len(out))


def read(text, holder=None):
    """`(data, errors)`: the normalised family file, or the errors that refuse
    it, each with its code and line, sorted by line. `holder` is the repository
    that holds the file (`owner/repo` or `org/project/repo`), or None to take it
    from the file's top-level `tickets`."""
    wrong = _version(text)
    if wrong:
        return None, [wrong]
    try:
        root, lines = _parse(text)
    except Invalid as exc:
        m = re.match(r"^line (\d+): (.*)$", str(exc), re.S)
        lineno, why = (int(m.group(1)), m.group(2)) if m else (1, str(exc))
        name = _bad_family_name(text, lineno)
        if name is not None:
            return None, [_error("bad-name", lineno,
                                 "the family `%s` is not a name: a letter, then letters, "
                                 "digits, `_` or `-`" % name, name=name)]
        return None, [_error("not-yaml-subset", lineno, why)]

    errors = []
    rows = text.splitlines()

    def line_of(dotted, default=1):
        return lines.get(dotted, default)

    for key in root:
        if key not in TOP_KEYS:
            errors.append(_error("unknown-key", line_of(key),
                                 "`%s` is not a key of the file (%s)" % (key, ", ".join(TOP_KEYS)),
                                 key=key))
    if "version" not in root:
        errors.append(_error("bad-shape", 1, "`version` is required: write `version: 1`"))

    # The holder: --holder, else the file's own `tickets` when it is a full name.
    tickets = root.get("tickets")
    if "tickets" in root and not isinstance(tickets, str):
        errors.append(_error("bad-shape", line_of("tickets"), "`tickets` is a repository's name"))
        tickets = None
    hparts = _holder_parts(holder)
    if hparts is None and holder is None and isinstance(tickets, str):
        hparts = _holder_parts(tickets)
    unresolved = []

    def resolve(name, lineno, what):
        """The full name of `name`, or None with its error recorded."""
        parts = _parts(name)
        if parts is None or len(parts) not in (1, 2, 3):
            errors.append(_error("bad-name", lineno,
                                 "%s `%s` is not a repository's name: one name, or a full "
                                 "`owner/repo` (`org/project/repo` on Azure DevOps), each part "
                                 "letters, digits, `.`, `_` or `-`, not starting with `-`, "
                                 "never `.` or `..`" % (what, name), name=name))
            return None
        if hparts is None:
            if len(parts) == 1:
                unresolved.append((lineno, name))
                return None
            return name
        if len(parts) == 1:
            return "/".join(hparts[:-1] + parts)
        if len(parts) != len(hparts):
            errors.append(_error("bad-name", lineno,
                                 "%s `%s` is not in the holder's shape: %s" % (
                                     what, name, "`owner/repo` on GitHub" if len(hparts) == 2
                                     else "`org/project/repo` on Azure DevOps"), name=name))
            return None
        return name

    top_tickets = None
    if isinstance(tickets, str):
        top_tickets = resolve(tickets, line_of("tickets"), "`tickets`")
    elif hparts is not None:
        top_tickets = "/".join(hparts)

    families = root.get("families")
    out = []
    seen = {}
    if "families" not in root:
        errors.append(_error("bad-shape", 1, "`families` is required: the families, by name"))
    elif not isinstance(families, dict) or not families:
        errors.append(_error("bad-shape", line_of("families"),
                             "`families` is a mapping of each family's name to its repositories"))
    else:
        for name, family in families.items():
            at = line_of("families." + name)
            if not isinstance(family, dict):
                errors.append(_error("bad-shape", at,
                                     "the family `%s` is a mapping: `repos`, and optionally "
                                     "`description` and `tickets`" % name, family=name))
                continue
            for key in family:
                if key not in FAMILY_KEYS:
                    errors.append(_error("unknown-key", line_of("families.%s.%s" % (name, key), at),
                                         "`%s` is not a key of a family (%s)"
                                         % (key, ", ".join(FAMILY_KEYS)), key=key, family=name))
            description = family.get("description", "")
            if not isinstance(description, str):
                errors.append(_error("bad-shape", line_of("families.%s.description" % name, at),
                                     "the description of `%s` is text" % name, family=name))
                description = ""
            own = top_tickets
            if "tickets" in family:
                fam_tickets = family["tickets"]
                tline = line_of("families.%s.tickets" % name, at)
                if isinstance(fam_tickets, str):
                    own = resolve(fam_tickets, tline, "the `tickets` of `%s`" % name)
                else:
                    errors.append(_error("bad-shape", tline,
                                         "the `tickets` of `%s` is a repository's name" % name,
                                         family=name))
            repos = family.get("repos")
            if "repos" not in family:
                errors.append(_error("bad-shape", at, "the family `%s` has no `repos`" % name,
                                     family=name))
                continue
            rline = line_of("families.%s.repos" % name, at)
            if (not isinstance(repos, list) or not repos
                    or not all(isinstance(r, str) for r in repos)):
                errors.append(_error("bad-shape", rline,
                                     "the `repos` of `%s` is a list of at least one repository's "
                                     "name" % name, family=name))
                continue
            full = []
            for repo, lineno in zip(repos, _item_lines(rows, rline, len(repos))):
                normal = resolve(repo, lineno, "the repository")
                if normal is None:
                    continue
                first = seen.get(normal.lower())
                if first is not None:
                    errors.append(_error(
                        "duplicate-repo", lineno,
                        "`%s` is in the family `%s` (line %d) and again in `%s` (line %d): a "
                        "repository belongs to one family, once"
                        % (normal, first[0], first[1], name, lineno),
                        repo=normal, families=[first[0], name], lines=[first[1], lineno]))
                    continue
                seen[normal.lower()] = (name, lineno)
                full.append(normal)
            out.append({"name": name, "description": description, "tickets": own, "repos": full})

    if unresolved:
        lineno, name = unresolved[0]
        errors.append(_error("bad-shape", lineno,
                             "`%s` is a bare name and nothing says whose: %s" % (name, NO_HOLDER),
                             name=name))
    elif hparts is None and not errors:
        errors.append(_error("bad-shape", 1, "nothing says which repository holds the file: %s"
                             % NO_HOLDER))
    if errors:
        return None, sorted(errors, key=lambda e: (e["line"], e["code"]))
    return {
        "version": VERSION,
        "provider": "github" if len(hparts) == 2 else "azure",
        "holder": "/".join(hparts),
        "tickets": top_tickets,
        "families": sorted(out, key=lambda f: f["name"]),
    }, []


def _load(path):
    """The file's text, or SystemExit(2) saying why it cannot be read."""
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            with open(path, "rb") as fh:
                raw = fh.read(MAX_BYTES + 1)
    except OSError as exc:
        raise SystemExit("families: cannot read %s: %s" % (path, exc.strerror or exc))
    if len(raw) > MAX_BYTES:
        raise SystemExit("families: %s is over %d bytes" % (path, MAX_BYTES))
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SystemExit("families: %s is not UTF-8" % path)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="families.py",
                                 description="Read a family file and print it normalised.")
    ap.add_argument("--holder", help="the repository that holds the file: owner/repo, or "
                                     "org/project/repo on Azure DevOps")
    ap.add_argument("file", help="the family file, or - for stdin")
    args = ap.parse_args(argv)
    if args.holder is not None and _holder_parts(args.holder) is None:
        print("families: --holder %r is not owner/repo or org/project/repo" % args.holder,
              file=sys.stderr)
        return 2
    try:
        text = _load(args.file)
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 2
    data, errors = read(text, args.holder)
    if errors:
        print(json.dumps({"errors": errors}, indent=2, ensure_ascii=False))
        return 1
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
