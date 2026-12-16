#!/usr/bin/env python3
"""A project's DAW settings, `.daw/config.yml`, read in one place.

The settings used to be loose lines in `AGENTS.md` (`Spec format: OpenSpec`),
which nothing validated and every agent read its own way. They are data now:
one file, committed in the project, validated against `daw/config.schema.json`
by this reader and by no other. A script that parses the file on its own is the
second copy that drifts.

The method's scripts run without PyYAML, so this is not YAML: it is the flat
`key: value` subset the schema needs. Comments and quoted values are read;
nesting, lists, anchors, aliases, flow and block scalars and a key written twice
are refused, because a reader that guesses at them reads a file differently
from the person who wrote it.

There are three levels, and where a file is decides its level, never what it
says: `organization` (the workspace's `.daw/config.yml`; until a workspace is
found, the repository's own file, which is also the rule for a repository with
no family), `repository` (the repository's file when it is not the workspace)
and `user` (`~/.daw/config.yml`). Every key of the schema says which levels may
set it (`x-daw-levels`) and how a lower level may move what a higher one set
(`x-daw-merge`); `resolve` refuses a move against it and never clamps one.

A missing file is `None`, and every caller treats `None` exactly like
`spec-format: daw`: that is what keeps today's flow for a project that set
nothing. An invalid file is `Invalid`, never read as `daw` — a setting nobody
can read is not a setting somebody chose.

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
# Highest first: a level may only move what the levels above it set.
LEVELS = ("organization", "repository", "user")
MERGES = ("lower", "higher", "subset", "superset", "allowed-in", "stricter-enum",
          "fixed", "own")


class Invalid(ValueError):
    """The file is there and is not settings this reader can vouch for."""


def _scalar(raw, lineno):
    """One value: a quoted string, an integer, or a bare word."""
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
    raw = re.split(r"\s#", raw, 1)[0].strip()
    if not raw:
        raise Invalid("line %d: a key with no value (nesting is not read here)" % lineno)
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    if raw[0] in "&*!|>[{-@`%":
        raise Invalid("line %d: `%s` is YAML this reader does not read (anchors, aliases, "
                      "tags, block or flow values, lists); write a plain value" % (lineno, raw))
    return raw


def parse(text):
    """The flat mapping `text` writes, or `Invalid` saying which line is not."""
    out = {}
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line in ("---", "..."):
            continue
        if line[0].isspace():
            raise Invalid("line %d: indented — nesting is not part of this file" % lineno)
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or not KEY.match(key):
            raise Invalid("line %d: expected `key: value`" % lineno)
        if key in out:
            raise Invalid("line %d: `%s` is written twice" % (lineno, key))
        out[key] = _scalar(value, lineno)
    return out


def load_schema():
    with open(SCHEMA, encoding="utf-8") as fh:
        return check_schema(json.load(fh))


def check_schema(schema):
    """`schema`, once every key in it says who may change it; else `Invalid`."""
    return schema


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
    data = parse(text)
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
    against the key's `x-daw-merge`. `mine` and `theirs` are (level, path)."""
    how = rule.get("x-daw-merge")
    before = theirs[2]

    def refuse(why):
        raise Invalid("`%s` in %s (%s) is %s, and %s (%s) set it to %s: %s; nothing is "
                      "clamped, so change one of the two files"
                      % (dotted, mine[1], mine[0], json.dumps(value), theirs[1], theirs[0],
                         json.dumps(before), why))

    if how == "fixed":
        refuse("only the organization sets it (`fixed`)")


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
            if isinstance(value, dict) and rule.get("x-daw-merge") != "fixed":
                continue
            if dotted in setter:
                _merge(dotted, rule, value, (level, path), setter[dotted])
            setter[dotted] = (level, path, value)
            _put(effective, dotted, value)
            origin[dotted] = level
    for dotted, value in _defaults(schema, "", {}).items():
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


def levels_for(repo):
    """The `(level, path, data)` of every file that applies to `repo`, highest
    first. The repository's own file is the organization level until the
    workspace is found (a later issue); the user's file comes last."""
    out = []
    own = os.path.join(repo, CONFIG)
    data = _level_file(own, CONFIG)
    if data is not None:
        out.append(("organization", own, data))
    user = user_config()
    if os.path.lexists(user) and not (os.path.lexists(own)
                                      and os.path.realpath(user) == os.path.realpath(own)):
        try:
            data = _level_file(user, user)
        except Invalid as why:
            raise Invalid("%s (the user level): %s" % (user, why))
        out.append(("user", user, data))
    return out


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


def spec_format(repo):
    """`daw` or `openspec`. No file reads as `daw`; an invalid one raises."""
    data = load(repo)
    return "daw" if data is None else data.get("spec-format", "daw")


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
        print("%s: none — today's flow (spec-format: daw)" % CONFIG)
        return 0
    for key in sorted(data):
        print("%s: %s" % (key, data[key]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
