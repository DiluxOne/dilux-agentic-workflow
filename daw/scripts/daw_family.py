#!/usr/bin/env python3
"""Whose repository the clone beside this one is (#293).

A family is declared by slug (`owner/repo`, `org/project/repo` on Azure
DevOps), and its clones are looked for beside the repository by the last part
of that slug. A clone of another organisation's repository of the same name
would pass for it, and its rules, its registry and its issues would be used.
So every command that reads, fetches or writes in a clone beside the
repository asks this first:

- `clone_of(root, slug)`: the path of the clone beside `root`, or None when
  there is no such folder (`beside(root, slug)` says where that is);
- `checked(path, slug)`: the same for a clone at `path`, for a command that is
  told where its clones are.

Both raise `Refused` when the clone's `origin` is not that repository. The
origin is read twice: as it is written in the clone's config, and as git
resolves it (`insteadOf`). One of the two naming the repository is enough,
over HTTPS or SSH and in any case (`forge.names`). A question git cannot
answer is `ask.CouldNotAsk`, never a clone that passes.

It only looks: the command that fixes it is printed, never run.
"""
import os
import shlex
import sys
from urllib.parse import quote

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, #236)
import forge  # noqa: E402

_URL_CHARS = 200


class Refused(Exception):
    """The clone is not the repository that was declared: `reason`, and `fix`,
    what a person runs."""

    def __init__(self, reason, fix):
        super().__init__(reason, fix)
        self.reason, self.fix = reason, fix

    def __str__(self):
        return "%s: %s" % (self.reason, self.fix)


def url_of(slug):
    """The HTTPS URL of `slug` on its forge, which its shape names."""
    parts = [quote(part, safe="") for part in slug.split("/")]
    if len(parts) == 3:
        return "https://dev.azure.com/%s/%s/_git/%s" % tuple(parts)
    return "https://github.com/%s.git" % "/".join(parts)


def beside(root, slug):
    """Where the clone of `slug` is looked for: `../<its last part>` of `root`."""
    return os.path.join(os.path.dirname(os.path.abspath(root)), slug.rsplit("/", 1)[-1])


def clone_of(root, slug):
    """The path of the clone of `slug` beside `root`, or None when there is no
    such folder. Raises `Refused` when it is another repository's."""
    return checked(beside(root, slug), slug)


def checked(path, slug):
    """`path`, the clone of `slug`, or None when there is no such folder.
    Raises `Refused` when its `origin` is not that repository."""
    if not os.path.isdir(path):
        return None
    clone_it = "clone %s at %s" % (slug, path)
    # Of a plain folder inside another repository git answers with the outer one.
    inside = ask.git(path, "rev-parse", "--show-prefix", timeout=30)
    if not inside.yes or inside.line:
        raise Refused("%s is not a clone of %s: it is a folder with no repository of its own"
                      % (path, slug), "move it away and %s" % clone_it)
    written = ask.git(path, "config", "--get-all", "remote.origin.url", no=(1,), timeout=30)
    urls = written.out.split("\n") if written.yes else [""]
    if not urls[0].strip():
        raise Refused("the clone at %s has no remote `origin`, so nothing says that it is %s"
                      % (path, slug), "run %s" % _names_it(path, "add", slug))
    resolved = ask.remote_url(path) or ""
    if not (forge.names(urls[0], slug) or forge.names(resolved, slug)):
        raise Refused("the clone at %s is another repository's: its `origin` is %s, and the "
                      "repository declared is %s" % (path, _shown(urls[0], resolved), slug),
                      "run %s, or, when that folder really is another repository, move it "
                      "away and %s" % (_names_it(path, "set-url", slug), clone_it))
    return path


def _names_it(path, verb, slug):
    """The command that makes `slug` the `origin` of the clone at `path`."""
    return "`git -C %s remote %s origin %s`" % (shlex.quote(path), verb, url_of(slug))


def _shown(written, resolved):
    """The origin for a person, with no credential in it."""
    written, resolved = (ask._safe(url, _URL_CHARS) for url in (written, resolved))
    return written if resolved in ("", written) else "%s (%s for git)" % (written, resolved)
