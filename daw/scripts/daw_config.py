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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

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
          "unasked", "fixed", "own")
# The sibling an `unasked` key is held to: the `superset` list that asks.
ASKS = "asks"


class Invalid(ValueError):
    """The file is there and is not settings this reader can vouch for."""


# Keys a file may still carry from an earlier version, and why they do nothing
# now. Each is dropped with a warning, at every level, before the schema is
# checked; any other unknown key is still `Invalid`.
RETIRED = {
    "spec-format": "the method version is the ticket's now (`what` in its state, "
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


def _without_retired(recorded):
    """A recorded `effective` or `origin` without the retired keys, which a
    record written before they retired still holds."""
    if not isinstance(recorded, dict):
        return recorded
    return {k: v for k, v in recorded.items() if k not in RETIRED}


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
        if how == "unasked" and not (parent is not None and rule.get("type") == "string"
                                     and _asks(props.get(ASKS))):
            raise Invalid("the schema's `%s` uses `unasked`, and `unasked` needs type: string and "
                          "an array `%s` beside it in the same mapping, merged as a `superset`"
                          % (dotted, ASKS))
        if how == "allowed-in" or (how == "subset" and "x-daw-allowed-in" in rule):
            sibling = rule.get("x-daw-allowed-in")
            if not _holds_allowed(props.get(sibling) if isinstance(sibling, str) else None):
                raise Invalid("the schema's `%s` uses `%s`, so its x-daw-allowed-in names the "
                              "sibling array that holds the allowed values, which only the "
                              "organization sets, or a repository narrows as a `subset` (it "
                              "names %s)" % (dotted, how, json.dumps(sibling)))
        elif "x-daw-allowed-in" in rule:
            raise Invalid("the schema's `%s` has x-daw-allowed-in, which only an `allowed-in` "
                          "or a `subset` key reads" % dotted)


def _asks(rule):
    """Is `rule` the list an `unasked` key is held to?"""
    return (isinstance(rule, dict) and rule.get("type") == "array"
            and rule.get("x-daw-merge") == "superset")


def _alone(rule):
    """The key of the mapping `rule` that stands alone in it (`unasked`), or
    None when it has none."""
    for key, sub in rule.get("properties", {}).items():
        if sub.get("x-daw-merge") == "unasked":
            return key
    return None


def _holds_allowed(rule):
    """May `rule`'s key hold the values another key is held to? An array the
    organization sets: alone, or with the repository only dropping items
    (`subset`). Never one the user level may set, whose list would then let a
    person's file decide what the organization allows."""
    if not isinstance(rule, dict) or rule.get("type") != "array":
        return False
    levels = rule.get("x-daw-levels")
    return levels == ["organization"] or (
        rule.get("x-daw-merge") == "subset" and isinstance(levels, list)
        and "organization" in levels and "user" not in levels)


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
TYPES = {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict,
         "null": type(None)}
# What a list item of the ticket state's schema (daw/state.schema.json) may
# carry: its history entries are objects. The config's schema keeps the
# narrower ITEM_KEYWORDS, so `check_schema` refuses an object item there.
OBJECT_ITEM_KEYWORDS = ITEM_KEYWORDS | {"properties", "required", "additionalProperties"}


def _show(values):
    return ", ".join(str(v) for v in values)


def _check(value, rule, name, known, item_known=ITEM_KEYWORDS):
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
    if isinstance(rule.get("type"), list):
        # One of several types, `["string", "null"]`: the state's nullable fields.
        kinds = [TYPES.get(t) if isinstance(t, str) else None for t in rule["type"]]
        if not kinds or None in kinds:
            raise Invalid("the schema's `%s` has type %r, which this reader does not check"
                          % (name, rule["type"]))
        if not any(type(value) is k for k in kinds):
            errors.append("`%s` must be one of the types %s" % (name, _show(rule["type"])))
            return errors
        if value is None:
            return errors               # null, where the schema allows it
        kind = None
    else:
        kind = TYPES.get(rule.get("type"))
    if rule.get("type") is not None and not isinstance(rule.get("type"), list) and kind is None:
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
            errors += _check(item, rule["items"], "%s[%d]" % (name, i), item_known, item_known)
    if isinstance(value, dict):
        if "properties" not in rule:
            errors.append("`%s` must be a single value, not a mapping" % name)
        else:
            errors += _mapping(value, rule, name + ".", item_known)
            errors += _not_alone(value, _alone(rule), name)
    elif "properties" in rule:
        errors.append("`%s` must be a mapping" % name)
    return errors


def _not_alone(data, key, name):
    """The ways a mapping breaks the key that stands alone in it: a reason
    with nothing in it, or another key beside it in the same file."""
    if key is None or key not in data:
        return []
    errors = []
    if isinstance(data[key], str) and not data[key].strip():
        errors.append("`%s.%s` needs its reason: it cannot be empty" % (name, key))
    beside = sorted(set(data) - {key})
    if beside:
        errors.append("`%s.%s` stands alone: take it out, or take out %s"
                      % (name, key, ", ".join("`%s`" % k for k in beside)))
    return errors


def _mapping(data, rule, prefix, item_known=ITEM_KEYWORDS):
    props = rule.get("properties", {})
    errors = ["`%s%s` is required" % (prefix, k) for k in rule.get("required", [])
              if k not in data]
    for key in sorted(data):
        if key not in props:
            if rule.get("additionalProperties", True) is False:
                errors.append("`%s%s` is not a setting (known: %s)"
                              % (prefix, key, ", ".join(sorted(props))))
            continue
        errors += _check(data[key], props[key], prefix + key, RULE_KEYWORDS, item_known)
    return errors


def validate(data, schema=None, item_known=ITEM_KEYWORDS):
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
    return _mapping(data, schema, "", item_known)


def _defaults(rule, prefix, out):
    """Every leaf default of the schema, by dotted key."""
    for key, sub in rule.get("properties", {}).items():
        if "properties" in sub and sub.get("x-daw-merge") != "fixed":
            _defaults(sub, prefix + key + ".", out)
        elif "default" in sub:
            out[prefix + key] = sub["default"]
    return out


def _file_text(path):
    try:
        if os.path.getsize(path) > MAX_BYTES:
            raise Invalid("%s is over %d bytes" % (path, MAX_BYTES))
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise Invalid("cannot read it (%s)" % type(exc).__name__)


def read(path):
    """The validated settings in the file at `path`, as written (no defaults)."""
    return read_text(_file_text(path), path)


def read_text(text, label="the file"):
    """The validated settings `text` writes, as written (no defaults): the
    same reading as `read`, for a file read from somewhere else (the
    workspace's, at a commit of the forge)."""
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise Invalid("%s is over %d bytes" % (label, MAX_BYTES))
    data, lines = _parse(text)
    _drop_retired(data, label)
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


def _moved(dotted, value, mine, theirs, why, what="it"):
    """The refusal of `value`, which `mine` sets against what `theirs` set."""
    return Invalid("`%s` in %s (%s) is %s, and %s (%s) set %s to %s: %s; nothing is "
                   "clamped, so change one of the two files"
                   % (dotted, mine[1], mine[0], json.dumps(value), theirs[1], theirs[0], what,
                      json.dumps(theirs[2]), why))


def _merge(dotted, rule, value, mine, theirs):
    """Refuse `value`, set at level `mine`, when it moves what `theirs` set
    against the key's `x-daw-merge`. `mine` is (level, path); `theirs` is
    (level, path, value) of the file that set it last."""
    how = rule.get("x-daw-merge")
    before = theirs[2]

    def refuse(why):
        raise _moved(dotted, value, mine, theirs, why)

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
                   % (json.dumps(order[-1]) if isinstance(order[-1], bool) else order[-1],
                      ", ".join(json.dumps(v) if isinstance(v, bool) else str(v)
                                for v in order)))


def _replaced(dotted, rule, value, mine, setter):
    """The dotted keys of higher files that the mapping `value`, set at level
    `mine`, takes out: the lower file decides the form of a mapping that holds
    an `unasked` key, so its reason takes out all the rest, and anything else
    takes out a higher file's reason. A reason written over a mapping a higher
    file's `asks` asks for raises `Invalid`."""
    key = _alone(rule)
    if key is None:
        return []
    alone, asks = "%s.%s" % (dotted, key), "%s.%s" % (dotted, ASKS)
    if key not in value:
        return [alone] if alone in setter else []
    if asks in setter and setter[asks][2]:
        raise _moved(alone, value[key], mine, setter[asks],
                     "a lower level may not drop what a higher one asks for (`unasked`)",
                     "`%s`" % asks)
    return [k for k in setter if k.startswith(dotted + ".") and k != alone]


def _allowed(dotted, rule, setter, schema_defaults):
    """A value whose key names an `x-daw-allowed-in` has to be one of the list
    that sibling holds, and a list has to hold nothing else."""
    level, path, value = setter[dotted]
    prefix = dotted.rpartition(".")[0]
    sibling = (prefix + "." if prefix else "") + rule["x-daw-allowed-in"]
    if sibling in setter:
        where, allowed = "%s (%s)" % (setter[sibling][1], setter[sibling][0]), setter[sibling][2]
    elif sibling in schema_defaults:
        where, allowed = "the schema's default", schema_defaults[sibling]
    else:
        return  # nobody declared the list, so nothing narrows it
    outside = [v for v in (value if isinstance(value, list) else [value])
               if not any(_same(v, a) for a in allowed)]
    if outside:
        raise Invalid("`%s` in %s (%s) %s %s, which is not in `%s` as %s sets it (%s): it must "
                      "be one of those (`allowed-in`)"
                      % (dotted, path, level, "holds" if isinstance(value, list) else "is",
                         json.dumps(outside[0]), sibling, where, json.dumps(allowed)))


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
                above = ""
                if dotted in setter:
                    # A relaxation of what a higher level set: name both files
                    # and both values, so the reader knows which one to change.
                    above = (" (it is %s here, and %s (%s) set it to %s)"
                             % (json.dumps(value), setter[dotted][1], setter[dotted][0],
                                json.dumps(setter[dotted][2])))
                raise Invalid("`%s` in %s cannot be set at the %s level: only %s may set it%s"
                              % (dotted, path, level, ", ".join(allowed) or "no level", above))
            if isinstance(value, dict) and rule.get("x-daw-merge") != "fixed":
                gone = _replaced(dotted, rule, value, (level, path), setter)
                for key in gone:
                    del setter[key], origin[key]
                effective = _without(effective, gone)
                continue
            if dotted in setter:
                _merge(dotted, rule, value, (level, path), setter[dotted])
            setter[dotted] = (level, path, value)
            _put(effective, dotted, value)
            origin[dotted] = level
    defaults = _defaults(schema, "", {})
    for dotted in sorted(setter):
        rule = _rule(schema, dotted)
        if "x-daw-allowed-in" in rule:
            _allowed(dotted, rule, setter, defaults)
    for dotted, value in defaults.items():
        if dotted not in origin:
            _put(effective, dotted, value)
            origin[dotted] = "default"
    return effective, origin


def _level_text(path, label):
    """The text of the file at `path`, or None when there is none. A file that
    is a symlink, or is not a regular file, is `Invalid`: settings that live
    somewhere else are somebody else's."""
    if not os.path.lexists(path):
        return None
    if os.path.islink(path) or not os.path.isfile(path):
        raise Invalid("%s is not a regular file" % label)
    return _file_text(path)


def _level_file(path, label):
    """The settings in `path`, or None when there is none."""
    text = _level_text(path, label)
    return None if text is None else read_text(text, label)


def user_config():
    """`~/.daw/config.yml`: HOME decides where it is."""
    return os.path.join(os.path.expanduser("~"), CONFIG)


def user_sizes(adapter):
    """`models.sizes.<adapter>` of the live user file, `{size: model}` (#115).

    Read from `~/.daw/config.yml` itself and never from a ticket's record,
    which is committed and holds the file of whoever classified it. Raises
    `Invalid` when the file is there and cannot be read."""
    path = user_config()
    data = _level_file(path, path) or {}
    return ((data.get("models") or {}).get("sizes") or {}).get(adapter) or {}


def level_texts(repo, workspace=None, organization=None):
    """`[(level, label, text)]` of every file that applies to `repo`, highest
    first, the text None where a level has no file.

    The organization level is the workspace's file: a directory (`workspace`,
    as `daw config show --workspace` passes it) or text read from the forge
    (`organization`, a `(label, text)` pair; text None when the workspace has
    no file). The repository's own file is then the repository level. With
    neither, or when the repository is the workspace, the repository's own
    file is the organization level and there is no repository level. The
    user's file, `~/.daw/config.yml`, comes last.
    """
    out, files = [], []
    own = os.path.join(repo, CONFIG)
    if organization is not None:
        out.append(("organization", organization[0], organization[1]))
        chain = [("repository", own, CONFIG)]
    elif workspace is not None and os.path.realpath(workspace) != os.path.realpath(repo):
        top = os.path.join(workspace, CONFIG)
        chain = [("organization", top, top), ("repository", own, CONFIG)]
    else:
        chain = [("organization", own, CONFIG)]
    for level, path, label in chain:
        out.append((level, path, _level_text(path, label)))
        files.append(os.path.realpath(path))
    user = user_config()
    if os.path.lexists(user) and os.path.realpath(user) not in files:
        try:
            out.append(("user", user, _level_text(user, user)))
        except Invalid as why:
            raise Invalid("%s (the user level): %s" % (user, why))
    return out


def levels_from(texts):
    """The `(level, label, data)` of each text that is there."""
    out = []
    for level, label, text in texts:
        if text is None:
            continue
        try:
            out.append((level, label, read_text(text, label)))
        except Invalid as why:
            if level == "user":
                raise Invalid("%s (the user level): %s" % (label, why))
            raise
    return out


def levels_for(repo, workspace=None, organization=None):
    """The `(level, path, data)` of every file that applies to `repo`, highest
    first (`level_texts` says which file is which level)."""
    return levels_from(level_texts(repo, workspace, organization))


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


def _effective(levels):
    """`(effective, origin)` of resolved levels, `(None, {})` when there are
    none; `version` is the highest file's."""
    if not levels:
        return None, {}
    effective, origin = resolve(levels)
    effective["version"] = levels[0][2]["version"]
    return effective, origin


# ── the config a ticket used, recorded when it leaves CLASSIFY (#100) ────────
#
# A member repository's organization level is its workspace's file, read from
# the forge. It is read once per ticket, when the ticket leaves CLASSIFY, and
# written to `.daw-sessions/config-<ticket>.json`; the state carries
# `config: {workspace_sha, digest}`. For the rest of the ticket every reader
# goes through `load`, which reads that record and never the live files, so a
# change in the workspace reaches the next ticket and not the one under way.
# The hooks never call the network: only `record` reads the workspace.

SESSIONS = ".daw-sessions"
_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# The phases where the live files are read: no ticket, or the ticket is being
# classified and has recorded nothing yet.
_LIVE_PHASES = ("IDLE", "CLASSIFY")


class Tampered(Invalid):
    """The recorded config no longer matches what the state recorded."""


def record_path(repo, ticket):
    if not isinstance(ticket, str) or not _TICKET.match(ticket):
        raise Invalid("the ticket %r cannot name a recorded config (letters, digits, `.`, "
                      "`_` and `-` only)" % (ticket,))
    # The ticket's folder (`daw/tickets/<ID>/config.json`, #103), committed
    # with it; `.daw-sessions/` for a legacy ticket. One resolver says which.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_state
    return daw_state.config_path(repo, ticket)


def record_name(ticket):
    return "config-%s.json" % ticket


def digest(organization_text, repository_text):
    """sha256 over the canonical JSON of the two texts a gate's keys come
    from. The user level holds no key a gate reads (`x-daw-levels`), so it is
    recorded and left out."""
    import hashlib
    blob = json.dumps([organization_text, repository_text], sort_keys=True,
                      separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _jsonable(value):
    return json.loads(json.dumps(value, sort_keys=True))


def build_record(repo, ticket):
    """The record of `ticket` for `repo`, read now, as a dict; nothing is
    written. Raises `daw_workspace.Unreachable` when the workspace cannot be
    read, and `Invalid` when the files do not resolve (a relaxation names the
    key, both files and both values)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_workspace
    try:
        ws = daw_workspace.find(repo)
    except daw_workspace.Invalid as why:
        raise Invalid("AGENTS.md § Repo family: %s" % why)
    except ask.CouldNotAsk as why:
        # What this repository declares is not known, so neither is whose
        # config it takes: an unread workspace, never a repository with none.
        raise daw_workspace.Unreachable(
            "which workspace this repository belongs to is not known: `%s` could not be asked: %s"
            % (why.question, why.why.rstrip(".")), [why.how[:1].lower() + why.how[1:]])
    if ws == daw_workspace.NO_FAMILY:
        workspace, texts = None, level_texts(repo)
    else:
        got = daw_workspace.read_config(repo, ws)
        workspace = {"slug": ws["slug"], "sha": got["sha"], "how": got["how"]}
        label = "%s@%s:%s" % (ws["slug"], got["sha"], daw_workspace.CONFIG_PATH)
        texts = level_texts(repo, organization=(label, got["text"]))
    effective, origin = _effective(levels_from(texts))
    by_level = {level: {"label": label, "text": text} for level, label, text in texts}
    org = by_level.get("organization")
    rep = by_level.get("repository")
    return {
        "ticket": ticket,
        "workspace": workspace,
        "organization": org,
        "repository": rep,
        "user": by_level.get("user"),
        "effective": _jsonable(effective),
        "origin": origin,
        "digest": digest(org["text"] if org else None, rep["text"] if rep else None),
    }


def record(repo, ticket):
    """Read the config `ticket` will use, write its record and witness it in
    the journal. Returns `{"workspace_sha", "digest"}`, the state's `config`.

    Fails closed: `daw_workspace.Unreachable` and `Invalid` propagate, and no
    record is written; an older copy is never read.
    """
    path = record_path(repo, ticket)
    rec = build_record(repo, ticket)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_receipt
    daw_receipt.witness(repo, record_name(ticket), {"ticket": ticket, "digest": rec["digest"]})
    return {"workspace_sha": rec["workspace"]["sha"] if rec["workspace"] else None,
            "digest": rec["digest"]}


def _added_since(recorded_origin, origin):
    """The dotted keys `origin` holds at the schema's default that a recorded
    `origin` does not name at all: keys added to the schema after the record
    was written."""
    if not isinstance(recorded_origin, dict):
        return set()
    return {k for k, level in origin.items() if level == "default" and k not in recorded_origin}


def _without(effective, dotted_keys):
    """`effective` without `dotted_keys`, a mapping they emptied dropped too."""
    out = json.loads(json.dumps(effective))
    for dotted in dotted_keys:
        parts, node, trail = dotted.split("."), out, []
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            trail.append((node, part))
            node = node[part]
        if isinstance(node, dict):
            node.pop(parts[-1], None)
        for parent, part in reversed(trail):
            if parent[part] == {}:
                del parent[part]
    return out


def verify_record(repo, ticket, expected):
    """The recorded effective config of `ticket`, once it is the one the state
    recorded: `expected` is the state's `config`. Raises `Tampered` when the
    record is missing, its digest differs from the state's or from its own
    texts, or its texts no longer resolve to its `effective`."""
    path = record_path(repo, ticket)
    where = os.path.relpath(path, repo).replace(os.sep, "/")
    if not isinstance(expected, dict) or not isinstance(expected.get("digest"), str):
        raise Tampered("the state's `config` is not `{workspace_sha, digest}`")
    try:
        if os.path.islink(path) or os.path.getsize(path) > 4 * MAX_BYTES:
            raise Tampered("%s is not a regular file of a recorded config" % where)
        with open(path, encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise Tampered("%s cannot be read (%s)" % (where, type(exc).__name__))
    if not isinstance(rec, dict):
        raise Tampered("%s is not a recorded config" % where)

    def text(level):
        entry = rec.get(level)
        if entry is None:
            return None, None
        if not isinstance(entry, dict) or not isinstance(entry.get("label"), str) \
                or not (entry.get("text") is None or isinstance(entry.get("text"), str)):
            raise Tampered("%s: its `%s` level is not `{label, text}`" % (where, level))
        return entry["label"], entry["text"]

    org, rep, usr = text("organization"), text("repository"), text("user")
    ws = rec.get("workspace")
    ws_sha = ws.get("sha") if isinstance(ws, dict) else None
    if rec.get("ticket") != ticket or rec.get("digest") != expected["digest"] \
            or digest(org[1], rep[1]) != expected["digest"] \
            or ws_sha != expected.get("workspace_sha"):
        raise Tampered("%s does not match the config the state recorded when %s left "
                       "CLASSIFY: it was edited after it was written" % (where, ticket))
    texts = [(lv, t[0], t[1]) for lv, t in
             (("organization", org), ("repository", rep), ("user", usr)) if t[0] is not None]
    try:
        effective, origin = _effective(levels_from(texts))
    except Invalid as why:
        raise Tampered("%s no longer resolves (%s): it was edited after it was written"
                       % (where, why))
    # A record written before a key retired still carries it in `effective`
    # and `origin` (the schema's default, or a file's value): it does nothing
    # now, so it is no edit, and a ticket in flight at the update moves on.
    # …and one written before a key was ADDED lacks its default: the default
    # is what it resolves to now, which no file of the record set, so it is
    # no edit either (#105 added `verify.*`).
    added = _added_since(rec.get("origin"), origin)
    if _without_retired(rec.get("effective")) != _without(_jsonable(effective), added) \
            or _without_retired(rec.get("origin")) != {k: v for k, v in origin.items()
                                                       if k not in added}:
        raise Tampered("%s: its `effective` is not what its files resolve to: it was edited "
                       "after it was written" % where)
    return effective


def _ticket_config(repo):
    """`(ticket, config)` when the state is past CLASSIFY and holds `config`."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import daw_state
        with open(daw_state.state_path(repo), encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(state, dict) or state.get("phase", "IDLE") in _LIVE_PHASES:
        return None
    if state.get("config") is None or not state.get("ticket"):
        return None
    return state["ticket"], state["config"]


def load(repo):
    """The project's effective settings, or None when no level has a file.

    Inside a ticket past CLASSIFY whose state holds `config`, the recorded
    config (`verify_record`, `Tampered` when it was edited); otherwise the
    levels on this disk, resolved (`resolve`); `version` is the highest file's.
    """
    held = _ticket_config(repo)
    if held is not None:
        return verify_record(repo, held[0], held[1])
    return _effective(levels_for(repo))[0]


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
    sys.exit(ask.answered("daw config", main))
