#!/usr/bin/env python3
"""The workspace a repository belongs to, found in one place (#100).

A repository in a family names its workspace in the `## Repo family` section of
its `AGENTS.md` (`| Workspace | owner/repo |`). Three scripts parsed that field,
each with its own regex; the config loader needs it too. This is the one parser.

`find(root)` answers one of three things:

- `{"provider": "github"|"azure", "slug"}`: the workspace, in the forge's own
  form (`owner/repo` on GitHub, `org/project/repo` on Azure DevOps).
- `NO_FAMILY`: a standalone repository, a monorepo, or the workspace itself
  (its origin is the Workspace slug, or it holds the family map).
- `Invalid`: the field is not a slug of two or three parts, or names two
  families, which is not supported yet.

It reads the COMMITTED `AGENTS.md` (`git show HEAD:AGENTS.md`), so a Workspace
row planted in the working tree does not choose where the organization's rules
come from; the working tree is read only when there is no commit.

`read_config(root, ws)` reads the workspace's `.daw/config.yml` at its default
branch: the forge first (`forge.file_at_default`), then a sibling clone that
already exists, fetched first, and only when its `origin` is the workspace's
(`daw_family`). It never clones, and it never falls back to an older copy: when
both fail it raises `Unreachable` with the remedies.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ask  # noqa: E402  (the one place that starts git, #236)
import daw_family  # noqa: E402
import forge  # noqa: E402

NO_FAMILY = "no-family"
CONFIG_PATH = ".daw/config.yml"
FAMILY_MAPS = ("daw-family.md", "familia.md")
_SECTION = re.compile(r"^##\s+Repo family\s*$", re.MULTILINE | re.IGNORECASE)
_ROW = re.compile(r"^\|\s*(?P<k>[A-Za-z ]+?)\s*\|\s*(?P<v>.+?)\s*\|\s*$")
_PART = re.compile(r"^[A-Za-z0-9._-]+$")
TWO_FAMILIES = ("a repository in two families is not supported yet: name one Workspace in "
                "the one `## Repo family` section of AGENTS.md")


class Invalid(ValueError):
    """The `## Repo family` section names no workspace this can vouch for."""


class Unreachable(Exception):
    """The workspace's config could not be read, from the forge or a clone."""

    def __init__(self, reason, remedies):
        super().__init__(reason)
        self.reason = reason
        self.remedies = list(remedies)

    def __str__(self):
        return "%s. To fix it: %s." % (self.reason, "; or ".join(self.remedies))


def agents_text(root):
    """The committed AGENTS.md; the working tree's only when there is no commit.
    Raises `ask.CouldNotAsk`: one git cannot read is not one with no family."""
    if ask.head(root) is not None:
        return ask.file_at(root, "HEAD", "AGENTS.md") or ""
    try:
        with open(os.path.join(root, "AGENTS.md"), encoding="utf-8") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return ""


def declared(text):
    """The workspace the `## Repo family` section of `text` names, as
    `{"provider", "slug"}`, or None without a section or a Workspace row.
    Raises `Invalid` for a slug of the wrong shape or two families."""
    sections = list(_SECTION.finditer(text or ""))
    if not sections:
        return None
    if len(sections) > 1:
        raise Invalid("AGENTS.md has %d `## Repo family` sections: %s"
                      % (len(sections), TWO_FAMILIES))
    body = text[sections[0].end():]
    nxt = re.search(r"^##\s+", body, re.MULTILINE)
    if nxt:
        body = body[:nxt.start()]
    rows = []
    for line in body.splitlines():
        m = _ROW.match(line.strip())
        if m and m.group("k").strip().lower() == "workspace":
            rows.append(m.group("v").strip())
    if not rows:
        return None
    if len(rows) > 1:
        raise Invalid("the `## Repo family` section has %d Workspace rows: %s"
                      % (len(rows), TWO_FAMILIES))
    # A parenthesised note after the slug (`owner/ws (the map)`) is prose.
    value = re.sub(r"\s*\(.*\)$", "", rows[0]).strip().strip("`")
    words = [w for w in re.split(r"[\s,;]+", value) if w]
    if len(words) > 1:
        raise Invalid("the Workspace row names %s: %s" % (", ".join(words), TWO_FAMILIES))
    parts = value.split("/")
    if len(parts) not in (2, 3) or not all(_PART.match(p) and not p.startswith("-")
                                           for p in parts):
        raise Invalid("the Workspace field (%r) is not a slug: `owner/repo` on GitHub, "
                      "`org/project/repo` on Azure DevOps" % value)
    return {"provider": "github" if len(parts) == 2 else "azure", "slug": value}


def _own_slug(root):
    remote = forge.parse_remote(ask.remote_url(root))
    return remote["slug"] if remote else None


def holds_map(root):
    """The COMMITTED tree holds the family map; the working tree only when there
    is no commit. An untracked `familia.md` must not turn a member into the
    workspace, which would drop the workspace's rules (#100)."""
    if ask.head(root) is not None:
        return bool(ask.git(root, "ls-tree", "--name-only", "HEAD", "--", *FAMILY_MAPS,
                            timeout=30).line)
    return any(os.path.isfile(os.path.join(root, name)) for name in FAMILY_MAPS)


def is_workspace(root, ws):
    """The repository is the workspace: its origin is the slug, or it holds the map.

    The `origin` remote is the clone's own git config, trusted as the rest of
    the local git setup is (DAW reads its forge from it too); the map is read
    from the committed tree only."""
    own = _own_slug(root)
    if own and own.lower() == ws["slug"].lower():
        return True
    return holds_map(root)


def find(root):
    """`{"provider", "slug"}`, `NO_FAMILY`, or raises `Invalid`, or
    `ask.CouldNotAsk` when git cannot say what this repository declares."""
    ws = declared(agents_text(root))
    if ws is None or is_workspace(root, ws):
        return NO_FAMILY
    return ws


def refuse_azure(ws, who):
    """The family flow on Azure DevOps is #90: a script that only asks `gh`
    says so, instead of handing an Azure slug to `gh`."""
    if ws and ws.get("provider") == "azure":
        return ("%s: the workspace %s is on Azure DevOps, and the family flow on Azure "
                "DevOps is #90; this script reads a GitHub workspace only." % (who, ws["slug"]))
    return None


def _login(ws):
    login = "`gh auth login`" if ws["provider"] == "github" else "`az login`"
    return "log in to the forge (%s) so the workspace can be read" % login


def _remedies(ws, sibling):
    return [_login(ws),
            "run `git fetch` in the sibling clone at %s" % sibling,
            "clone the workspace %s next to this repository, at %s" % (ws["slug"], sibling)]


def _default_branch(clone):
    name = ask.default_branch(clone)
    if name:
        return name
    return next((n for n in ("main", "master")
                 if ask.commit(clone, "refs/remotes/origin/" + n) is not None), None)


def _from_clone(clone):
    """`({"text", "sha"}, None)` at `origin/<default>` of `clone`, after a
    fetch, or `(None, why)`."""
    try:
        ask.git(clone, "fetch", "--quiet", "origin", act=True, timeout=60).must()
        branch = _default_branch(clone)
        sha = ask.commit(clone, "refs/remotes/origin/%s" % branch) if branch else None
        if not re.match(r"^[0-9a-f]{40}$", sha or ""):
            return None, "it names no default branch of origin"
        return {"text": ask.file_at(clone, sha, CONFIG_PATH), "sha": sha}, None
    except ask.CouldNotAsk as why:
        return None, str(why)


def read_config(root, ws):
    """The workspace's `.daw/config.yml` at its default branch, as
    `{"text": str|None, "sha", "how"}`. Raises `Unreachable` when neither the
    forge nor a sibling clone answers, and when the clone there is another
    repository's: an older copy is never used, nor somebody else's file."""
    root = os.path.abspath(root)
    got = forge.file_at_default(ws["slug"], CONFIG_PATH, root)
    if got is not forge.NO_VERDICT:
        return {"text": got["text"], "sha": got["sha"], "how": "forge"}
    sibling = daw_family.beside(root, ws["slug"])
    got = why = None
    try:
        if daw_family.clone_of(root, ws["slug"]) is not None:
            got, why = _from_clone(sibling)
    except daw_family.Refused as wrong:
        raise Unreachable("the workspace %s did not answer through the forge, and %s"
                          % (ws["slug"], wrong.reason), [_login(ws), wrong.fix]) from None
    except ask.CouldNotAsk as could_not:
        why = str(could_not)
    if got is not None:
        return {"text": got["text"], "sha": got["sha"], "how": "clone at %s" % sibling}
    if why is not None:
        reason = ("the workspace %s did not answer through the forge, and the sibling clone "
                  "at %s could not be fetched or read (%s)"
                  % (ws["slug"], sibling, why.rstrip(".")))
    else:
        reason = ("the workspace %s did not answer through the forge, and there is no "
                  "clone of it at %s" % (ws["slug"], sibling))
    raise Unreachable(reason, _remedies(ws, sibling))
