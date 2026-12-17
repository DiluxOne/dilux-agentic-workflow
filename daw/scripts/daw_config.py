#!/usr/bin/env python3
"""A project's DAW settings, `.daw/config.yml`, read in one place.

The settings used to be loose lines in `AGENTS.md`, which nothing validated
and every agent read its own way. They are data now:
one file, committed in the project, validated against `daw/config.schema.json`
by this reader and by no other. A script that parses the file on its own is the
second copy that drifts.

The method's scripts run without PyYAML, so this is not YAML: it is the subset
the schema needs. Version 1 is flat `key: value` lines; version 2 also reads
mappings nested up to four levels and lists of scalars (`- item` and `[a, b]`).
Comments, quoted values, integers and true/false are read; anchors, aliases,
tags, block scalars, flow mappings, a second document, a key written twice at
any depth and a tab in the indentation are refused with their line, because a
reader that guesses at them reads a file differently from the person who wrote
it.

There are three levels, and where a file is decides its level, never what it
says: `organization` (the workspace's `.daw/config.yml`; until a workspace is
found, the repository's own file, which is also the rule for a repository with
no family), `repository` (the repository's file when it is not the workspace)
and `user` (`~/.daw/config.yml`). Every key of the schema says which levels may
set it (`x-daw-levels`) and how a lower level may move what a higher one set
(`x-daw-merge`); `resolve` refuses a move against it and never clamps one.

A missing file is `None`, and every caller reads `None` as "nothing set": the
schema's defaults, and today's flow. An invalid file is `Invalid`, never read as
the defaults — a setting nobody can read is not a setting somebody chose.

A key the method retired (`RETIRED`) is the one exception to "unknown is
invalid": a file that still has it loads, the key is dropped from that file's
data before the schema sees it, and a warning naming the file and the key goes
to stderr. Updating DAW must not stop a repository loading because of a
setting that no longer does anything.

    daw_config.py --repo .
"""
import argparse
import json
import os
import re
import sys

CONFIG = os.path.join(".daw", "config.yml")
SCHEMA = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir,
                      "config.schema.json")
# Far above anything the schema can hold; a file past it is not settings.
MAX_BYTES = 64 * 1024
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
# `models.sizes.<adapter>.<size>` is the deepest key the roadmap needs.
MAX_DEPTH = 4
# Highest first: a level may only move what the levels above it set.
LEVELS = ("organization", "repository", "user")
MERGES = ("lower", "higher", "subset", "superset", "allowed-in", "stricter-enum",
          "fixed", "own")


class Invalid(ValueError):
    """The file is there and is not settings this reader can vouch for."""


# Keys a file may still carry from an earlier version, and why they do nothing
# now. Each is dropped with a warning, at every level, before the schema is
# checked; any other unknown key is still `Invalid`.
RETIRED = {
    "spec-format": "the method version is the ticket's now (`what` in .daw-state.json, "
                   "written when it leaves CLASSIFY): a new ticket's what is an OpenSpec change",
}


def _drop_retired(data, path):
    """`data` without the retired keys, each one warned about on stderr: the
    file and the key, never the value."""
    if not isinstance(data, dict):
        return data
    for key in sorted(set(data) & set(RETIRED)):
        del data[key]
        print("daw_config: %s sets `%s`, which no longer does anything and is ignored: %s. "
              "Remove it from the file." % (path, key, RETIRED[key]), file=sys.stderr)
    return data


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


def parse(text):
    """The mapping `text` writes, or `Invalid` saying which line is not."""
    return _parse(text)[0]


def _flat(data, lines):
    """A version 1 file is flat `key: value` lines, as it always was."""
    for key in sorted(data, key=lambda k: lines.get(k, 0)):
        if isinstance(data[key], dict):
            raise Invalid("line %d: `%s` has no value of its own (it nests a mapping), and "
                          "version 1 is flat; write `version: 2`" % (lines.get(key, 0), key))
        if isinstance(data[key], list):
            raise Invalid("line %d: `%s` is a list, which this reader does not read in "
                          "version 1: version 1 is flat; write `version: 2`"
                          % (lines.get(key, 0), key))


def load_schema():
    with open(SCHEMA, encoding="utf-8") as fh:
        return check_schema(json.load(fh))


def check_schema(schema):
    """`schema`, once every key in it, at every depth, says who may change it.

    Each key carries `x-daw-levels` (the levels whose file may set it) and
    `x-daw-merge` (how a lower level may move it), and they have to fit the
    key: a key missing either, or declaring one its type cannot honour, raises
    `Invalid` naming the dotted key. No key can be added without saying who
    may change it, so none falls back to "anyone may set anything".
    """
    if not isinstance(schema, dict):
        raise Invalid("the schema is not an object")
    unknown = sorted(set(schema) - TOP_KEYWORDS)
    if unknown:
        raise Invalid("the schema uses %s, which this reader does not check" % ", ".join(unknown))
    _check_keys(schema.get("properties", {}), None, "")
    return schema


def _check_keys(props, parent, prefix):
    """`parent` is (dotted key, its levels) for keys nested in an object."""
    for name, rule in props.items():
        dotted = prefix + name
        if not isinstance(rule, dict):
            raise Invalid("the schema's `%s` is not an object" % dotted)
        bad = set(rule) - RULE_KEYWORDS
        if bad:
            raise Invalid("the schema's `%s` uses %s, which this reader does not check"
                          % (dotted, ", ".join(sorted(bad))))
        if "x-daw-levels" not in rule:
            raise Invalid("the schema's `%s` has no x-daw-levels: say which levels may set it"
                          % dotted)
        levels = rule["x-daw-levels"]
        if (not isinstance(levels, list) or not levels or len(set(levels)) != len(levels)
                or any(lv not in LEVELS for lv in levels)):
            raise Invalid("the schema's `%s` has x-daw-levels %s: it must list some of %s, "
                          "each once" % (dotted, json.dumps(levels), ", ".join(LEVELS)))
        if "x-daw-merge" not in rule:
            raise Invalid("the schema's `%s` has no x-daw-merge: say how a lower level may "
                          "move it" % dotted)
        how = rule["x-daw-merge"]
        if how not in MERGES:
            raise Invalid("the schema's `%s` has x-daw-merge %s: it must be one of %s"
                          % (dotted, json.dumps(how), ", ".join(MERGES)))
        if parent is not None and not set(levels) <= set(parent[1]):
            raise Invalid("the schema's `%s` may be set at %s, where its parent `%s` may not"
                          % (dotted, ", ".join(sorted(set(levels) - set(parent[1]))),
                             parent[0]))
        if how == "fixed" and levels != ["organization"]:
            raise Invalid("the schema's `%s` is `fixed`, which only the organization sets: its "
                          "x-daw-levels must be [organization]" % dotted)
        if "items" in rule:
            bad = set(rule["items"]) - ITEM_KEYWORDS
            if bad:
                raise Invalid("the schema's `%s` items use %s, which this reader does not "
                              "check" % (dotted, ", ".join(sorted(bad))))
        if "properties" in rule or rule.get("type") == "object":
            if how not in ("own", "fixed"):
                raise Invalid("the schema's `%s` is an object, so its x-daw-merge is `own` or "
                              "`fixed`, not `%s`" % (dotted, how))
            _check_keys(rule.get("properties", {}), (dotted, levels), dotted + ".")
            continue
        if how in ("lower", "higher") and rule.get("type") != "integer":
            raise Invalid("the schema's `%s` uses `%s`, and `%s` needs type: integer"
                          % (dotted, how, how))
        if how in ("subset", "superset") and rule.get("type") != "array":
            raise Invalid("the schema's `%s` uses `%s`, and `%s` needs type: array"
                          % (dotted, how, how))
        if how == "stricter-enum" and not (isinstance(rule.get("enum"), list) and rule["enum"]):
            raise Invalid("the schema's `%s` uses `stricter-enum`, and `stricter-enum` needs an "
                          "enum, written from the loosest value to the strictest" % dotted)
        if how == "allowed-in":
            sibling = rule.get("x-daw-allowed-in")
            other = props.get(sibling) if isinstance(sibling, str) else None
            if (other is None or other.get("type") != "array"
                    or other.get("x-daw-levels") != ["organization"]):
                raise Invalid("the schema's `%s` uses `allowed-in`, so its x-daw-allowed-in "
                              "names the sibling array only the organization sets, which holds "
                              "the allowed values (it names %s)" % (dotted, json.dumps(sibling)))
        elif "x-daw-allowed-in" in rule:
            raise Invalid("the schema's `%s` has x-daw-allowed-in, which only an `allowed-in` "
                          "key reads" % dotted)


def _same(a, b):
    """Equal and of the same type: `True == 1` in Python, and not in a schema."""
    return type(a) is type(b) and a == b


# The keywords this reader checks, and no more: a keyword it does not know is
# refused, so the schema cannot grow a rule nobody enforces.
TOP_KEYWORDS = {"$schema", "$id", "title", "description", "type", "additionalProperties",
                "required", "properties"}
RULE_KEYWORDS = {"description", "const", "enum", "type", "default", "properties", "required",
                 "additionalProperties", "items", "minimum", "maximum",
                 "x-daw-levels", "x-daw-merge", "x-daw-allowed-in"}
ITEM_KEYWORDS = {"description", "const", "enum", "type", "minimum", "maximum"}
TYPES = {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict}


def _show(values):
    return ", ".join(str(v) for v in values)


def _check(value, rule, name, known):
    """The ways one value breaks its rule; `name` is its dotted key."""
    bad = set(rule) - known
    if bad:
        raise Invalid("the schema's `%s` uses %s, which this reader does not check"
                      % (name, ", ".join(sorted(bad))))
    errors = []
    if "const" in rule and not _same(value, rule["const"]):
        errors.append("`%s` must be %s, not %r" % (name, json.dumps(rule["const"]), value))
    if "enum" in rule and not any(_same(value, v) for v in rule["enum"]):
        errors.append("`%s` must be one of %s, not %r" % (name, _show(rule["enum"]), value))
    kind = TYPES.get(rule.get("type"))
    if rule.get("type") is not None and kind is None:
        raise Invalid("the schema's `%s` has type %r, which this reader does not check"
                      % (name, rule["type"]))
    if kind and type(value) is not kind:
        errors.append("`%s` must be a%s %s" % (name, "n" if rule["type"][0] in "aeio" else "",
                                               rule["type"]))
        return errors
    if type(value) is int:
        if "minimum" in rule and value < rule["minimum"]:
            errors.append("`%s` must be at least %s, not %s" % (name, rule["minimum"], value))
        if "maximum" in rule and value > rule["maximum"]:
            errors.append("`%s` must be at most %s, not %s" % (name, rule["maximum"], value))
    if isinstance(value, list) and "items" in rule:
        for i, item in enumerate(value):
            errors += _check(item, rule["items"], "%s[%d]" % (name, i), ITEM_KEYWORDS)
    if isinstance(value, dict):
        if "properties" not in rule:
            errors.append("`%s` must be a single value, not a mapping" % name)
        else:
            errors += _mapping(value, rule, name + ".")
    elif "properties" in rule:
        errors.append("`%s` must be a mapping" % name)
    return errors


def _mapping(data, rule, prefix):
    props = rule.get("properties", {})
    errors = ["`%s%s` is required" % (prefix, k) for k in rule.get("required", [])
              if k not in data]
    for key in sorted(data):
        if key not in props:
            if rule.get("additionalProperties", True) is False:
                errors.append("`%s%s` is not a setting (known: %s)"
                              % (prefix, key, ", ".join(sorted(props))))
            continue
        errors += _check(data[key], props[key], prefix + key, RULE_KEYWORDS)
    return errors


def validate(data, schema=None):
    """The ways `data` breaks the schema, as sentences; empty when it does not.

    The subset of JSON Schema the file's schema uses — object, properties at
    any depth, required, additionalProperties, const, enum, type (string,
    integer, boolean, array, object), items, minimum, maximum — and the DAW
    keywords `check_schema` reads. A keyword this does not know is refused, so
    the schema cannot grow a rule nobody enforces.
    """
    schema = schema if schema is not None else load_schema()
    unknown = sorted(set(schema) - TOP_KEYWORDS)
    if unknown:
        raise Invalid("the schema uses %s, which this reader does not check" % ", ".join(unknown))
    if not isinstance(data, dict):
        return ["the file is not a mapping of settings"]
    return _mapping(data, schema, "")


def _defaults(rule, prefix, out):
    """Every leaf default of the schema, by dotted key."""
    for key, sub in rule.get("properties", {}).items():
        if "properties" in sub and sub.get("x-daw-merge") != "fixed":
            _defaults(sub, prefix + key + ".", out)
        elif "default" in sub:
            out[prefix + key] = sub["default"]
    return out


def read(path):
    """The validated settings in the file at `path`, as written (no defaults)."""
    try:
        if os.path.getsize(path) > MAX_BYTES:
            raise Invalid("%s is over %d bytes" % (path, MAX_BYTES))
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise Invalid("cannot read it (%s)" % type(exc).__name__)
    data, lines = _parse(text)
    _drop_retired(data, path)
    if _same(data.get("version"), 1):
        _flat(data, lines)
    schema = load_schema()
    errors = validate(data, schema)
    if errors:
        raise Invalid("; ".join(errors))
    return data


def _get(data, dotted):
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


def _put(data, dotted, value):
    parts = dotted.split(".")
    for part in parts[:-1]:
        data = data.setdefault(part, {})
    data[parts[-1]] = value


def _rule(schema, dotted):
    for part in dotted.split("."):
        schema = schema.get("properties", {}).get(part, {})
    return schema


def _leaves(data, rule, prefix=""):
    """(dotted key, value, rule) for each value a file sets, a `fixed`
    mapping counted as one value: nothing inside it moves on its own."""
    props = rule.get("properties", {})
    for key in sorted(data):
        if not prefix and key == "version":
            continue  # each file's own format: never merged
        sub = props.get(key, {})
        dotted = prefix + key
        yield dotted, data[key], sub
        if isinstance(data[key], dict) and sub.get("x-daw-merge") != "fixed":
            for leaf in _leaves(data[key], sub, dotted + "."):
                yield leaf


def _merge(dotted, rule, value, mine, theirs):
    """Refuse `value`, set at level `mine`, when it moves what `theirs` set
    against the key's `x-daw-merge`. `mine` is (level, path); `theirs` is
    (level, path, value) of the file that set it last."""
    how = rule.get("x-daw-merge")
    before = theirs[2]

    def refuse(why):
        raise Invalid("`%s` in %s (%s) is %s, and %s (%s) set it to %s: %s; nothing is "
                      "clamped, so change one of the two files"
                      % (dotted, mine[1], mine[0], json.dumps(value), theirs[1], theirs[0],
                         json.dumps(before), why))

    if how == "fixed":
        refuse("only the organization sets it (`fixed`)")
    elif how == "lower" and value > before:
        refuse("a lower level may only lower it (`lower`)")
    elif how == "higher" and value < before:
        refuse("a lower level may only raise it (`higher`)")
    elif how == "subset":
        extra = [v for v in value if not any(_same(v, b) for b in before)]
        if extra:
            refuse("a lower level may only drop items (`subset`), and %s is not in it"
                   % ", ".join("`%s`" % v for v in extra))
    elif how == "superset":
        missing = [b for b in before if not any(_same(v, b) for v in value)]
        if missing:
            refuse("a lower level may only add items (`superset`), and it leaves out %s"
                   % ", ".join("`%s`" % b for b in missing))
    elif how == "stricter-enum":
        order = rule["enum"]
        if order.index(value) < order.index(before):
            refuse("a lower level may only move it towards `%s` (`stricter-enum`: %s)"
                   % (order[-1], ", ".join(order)))


def _allowed(dotted, rule, setter, schema_defaults):
    """An `allowed-in` value has to be one of the list its sibling holds."""
    level, path, value = setter[dotted]
    prefix = dotted.rpartition(".")[0]
    sibling = (prefix + "." if prefix else "") + rule["x-daw-allowed-in"]
    if sibling in setter:
        where, allowed = "%s (%s)" % (setter[sibling][1], setter[sibling][0]), setter[sibling][2]
    elif sibling in schema_defaults:
        where, allowed = "the schema's default", schema_defaults[sibling]
    else:
        return  # nobody declared the list, so nothing narrows it
    if not any(_same(value, a) for a in allowed):
        raise Invalid("`%s` in %s (%s) is %s, which is not in `%s` as %s sets it (%s): it must "
                      "be one of those (`allowed-in`)"
                      % (dotted, path, level, json.dumps(value), sibling, where,
                         json.dumps(allowed)))


def resolve(levels, schema=None):
    """The effective settings of `levels` and, for each dotted key, the level
    that set it (`default` when it is the schema's).

    `levels` is a list of `(level, path, data)`, organization first, then
    repository, then user. A key a file's level may not set, or a value that
    moves against its key's `x-daw-merge`, raises `Invalid` naming the key and
    the files; nothing is silently clamped. `version` is each file's own and
    is never merged.
    """
    schema = load_schema() if schema is None else check_schema(schema)
    effective, origin, setter = {}, {}, {}
    for level, path, data in levels:
        if level not in LEVELS:
            raise Invalid("%s: %r is not a level (%s)" % (path, level, ", ".join(LEVELS)))
        errors = validate(data, schema)
        if errors:
            raise Invalid("%s: %s" % (path, "; ".join(errors)))
        for dotted, value, rule in _leaves(data, schema):
            allowed = rule.get("x-daw-levels", [])
            if level not in allowed:
                raise Invalid("`%s` in %s cannot be set at the %s level: only %s may set it"
                              % (dotted, path, level, ", ".join(allowed) or "no level"))
            if isinstance(value, dict) and rule.get("x-daw-merge") != "fixed":
                continue
            if dotted in setter:
                _merge(dotted, rule, value, (level, path), setter[dotted])
            setter[dotted] = (level, path, value)
            _put(effective, dotted, value)
            origin[dotted] = level
    defaults = _defaults(schema, "", {})
    for dotted in sorted(setter):
        rule = _rule(schema, dotted)
        if rule.get("x-daw-merge") == "allowed-in":
            _allowed(dotted, rule, setter, defaults)
    for dotted, value in defaults.items():
        if dotted not in origin:
            _put(effective, dotted, value)
            origin[dotted] = "default"
    return effective, origin


def _level_file(path, label):
    """The settings in `path`, or None when there is none. A file that is a
    symlink, or is not a regular file, is `Invalid`: settings that live
    somewhere else are somebody else's."""
    if not os.path.lexists(path):
        return None
    if os.path.islink(path) or not os.path.isfile(path):
        raise Invalid("%s is not a regular file" % label)
    return read(path)


def user_config():
    """`~/.daw/config.yml`: HOME decides where it is."""
    return os.path.join(os.path.expanduser("~"), CONFIG)


def levels_for(repo, workspace=None):
    """The `(level, path, data)` of every file that applies to `repo`, highest
    first.

    The workspace's file is the organization level and the repository's the
    repository level; with no workspace (finding it is a later issue), or when
    the repository is the workspace, the repository's own file is the
    organization level. The user's file, `~/.daw/config.yml`, comes last.
    """
    out, files = [], []
    own = os.path.join(repo, CONFIG)
    if workspace is not None and os.path.realpath(workspace) != os.path.realpath(repo):
        top = os.path.join(workspace, CONFIG)
        chain = [("organization", top, top), ("repository", own, CONFIG)]
    else:
        chain = [("organization", own, CONFIG)]
    for level, path, label in chain:
        data = _level_file(path, label)
        if data is not None:
            out.append((level, path, data))
        files.append(os.path.realpath(path))
    user = user_config()
    if os.path.lexists(user) and os.path.realpath(user) not in files:
        try:
            data = _level_file(user, user)
        except Invalid as why:
            raise Invalid("%s (the user level): %s" % (user, why))
        out.append(("user", user, data))
    return out


def _flat_view(effective, origin):
    """Each value `origin` names, by dotted key, with the level that set it."""
    return {dotted: {"value": _get(effective, dotted), "level": origin[dotted]}
            for dotted in sorted(origin)}


def show(repo, as_json=False, workspace=None, out=None):
    """`daw config show`: the effective settings and the level that set each.

    Returns the exit code: 0, or 2 with the reason on stderr when a file
    cannot be read or the levels do not agree.
    """
    out = out or sys.stdout
    try:
        levels = levels_for(repo, workspace)
        view = _flat_view(*resolve(levels)) if levels else {}
    except Invalid as why:
        print("the config cannot be read: %s" % why, file=sys.stderr)
        return 2
    if as_json:
        out.write(json.dumps(view, indent=2, sort_keys=True) + "\n")
    elif not levels:
        out.write("%s: none at any level — the schema's defaults\n" % CONFIG)
    else:
        for dotted, entry in view.items():
            value = entry["value"]
            shown = json.dumps(value) if isinstance(value, (list, bool, dict)) else value
            out.write("%s: %s  (%s)\n" % (dotted, shown, entry["level"]))
    return 0


def load(repo):
    """The project's effective settings, or None when no level has a file.

    The levels are resolved (`resolve`); `version` is the highest file's.
    """
    levels = levels_for(repo)
    if not levels:
        return None
    effective, _ = resolve(levels)
    effective["version"] = levels[0][2]["version"]
    return effective


def forge(repo):
    """`github`, `azure`, or None when the file does not set one (the origin
    remote decides then). An invalid file raises."""
    data = load(repo)
    return None if data is None else data.get("forge")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", default=".")
    args = ap.parse_args()
    try:
        data = load(args.repo)
    except Invalid as why:
        print("%s is invalid: %s" % (CONFIG, why), file=sys.stderr)
        return 2
    if data is None:
        print("%s: none — the schema's defaults" % CONFIG)
        return 0
    for key in sorted(data):
        print("%s: %s" % (key, data[key]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
