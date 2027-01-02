"""A clone of a repository of a family, for the tests: no network (#293).

`clone(base, slug, files=None)` makes `<base>/<repository>`, whose `origin` is
written `https://github.com/<slug>.git`, as on a person's machine, and that git
reaches, through `insteadOf` in that clone's own config, at a bare repository
under `base`, `bare(base, slug)`. So DAW reads whose clone it is, and a fetch
and a push go through with no forge. `files` is `{path: text}`, committed and
pushed to `main`; a clone always has a first commit. `repoint` gives an
`origin` another name over the same bare repository.
"""
import os
import pathlib
import subprocess

URL = "https://github.com/%s.git"


def git(root, *args):
    done = subprocess.run(["git", "-C", str(root), "-c", "user.name=Kit", "-c",
                           "user.email=kit@example.test", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True)
    assert done.returncode == 0, "git %s: %s" % (" ".join(args), done.stderr)
    return done.stdout.strip()


def bare(base, slug):
    """Where the repository behind the clone of `slug` is."""
    return pathlib.Path(base, "origins", slug + ".git")


def repoint(root, slug, origin):
    """`origin` of the clone at `root` is written as GitHub's `slug`, and git
    reaches it at the local repository `origin`."""
    url = URL % slug
    names = git(root, "remote").split()
    git(root, "remote", "set-url" if "origin" in names else "add", "origin", url)
    git(root, "config", "--add", "url.%s.insteadOf" % origin, url)


def clone(base, slug, files=None):
    origin, root = bare(base, slug), pathlib.Path(base, slug.rsplit("/", 1)[-1])
    os.makedirs(origin.parent, exist_ok=True)
    git(base, "init", "-q", "--bare", "-b", "main", str(origin))
    git(base, "init", "-q", "-b", "main", str(root))
    for path, text in (files or {"README.md": "# %s\n" % slug}).items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    repoint(root, slug, origin)
    git(root, "push", "-q", "-u", "origin", "main")
    git(root, "remote", "set-head", "origin", "main")
    return root
