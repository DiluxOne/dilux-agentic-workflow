#!/usr/bin/env python3
"""Which forge a repository lives on, and what it says about pull requests.

The `pr` gate and the boot's open-PR line are the two places DAW asks the forge
rather than the disk. They used to call `gh` directly, so a repository hosted in
Azure DevOps Repos got no verdict on every ticket. This module sits between them
and the CLIs: it picks the provider and NORMALIZES what it answers. It decides
nothing — the live states, the ticket-names-the-branch check and the receipt
stay in `validate-transition.py`, so both providers share one verdict path.

Providers:

- `github`: `gh`, with today's argv byte for byte.
- `azure`: `az` with the `azure-devops` extension, Azure DevOps Services only.

The provider is `forge:` in `.daw/config.yml` when it is set, else the origin
remote's host. A host this does not recognise keeps today's path, `gh`, which is
what asked every forge before this module existed (GitHub Enterprise hosts
included); with `forge: azure`, such a host (a mirror, a proxy) is read for the
Azure DevOps coordinates in its path. An invalid config is no provider: nothing is asked, and no verdict.

Every question has three answers, never two: the PRs, or `NO_VERDICT` when the
CLI is missing, unauthenticated, slow, failing or answers a shape it should not.
An error is never read as "no pull request". Read-only commands only, but for
the one write `daw new` asks for under `tickets.id-source: issue` (#106):
`create_issue` opens the ticket's issue or work item. What blocks an issue
(#154, `issue_blockers`) is only read.
"""
import contextlib
import contextvars
import json
import os
import re
import sys
from urllib.parse import unquote

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git, `gh` and `az`, #236)

NO_VERDICT = object()
TIMEOUT = 15
STATES = ("OPEN", "MERGED", "CLOSED")

# Hosts are matched whole, at the authority position of the URL, never as a
# substring: `evil.example/dev.azure.com/...` is not Azure DevOps.
_HTTPS = re.compile(r"^(?:https?|ssh|git)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/(.*)$", re.I)
_SCP = re.compile(r"^(?:[^@/]+@)?([^/:]+):(?!//)(.*)$")

# The environment every `gh` and `az` of the question under way runs in (#111):
# None, the process's own, unless a public question was handed `env` (a
# worker's, from `daw_worker.forge_env`). A credential travels only there,
# never on an argv.
_ENV = contextvars.ContextVar("forge_env", default=None)


@contextlib.contextmanager
def _using(env):
    token = _ENV.set(env)
    try:
        yield
    finally:
        _ENV.reset(token)


def _strip_git(name):
    return name[:-4] if name.lower().endswith(".git") else name


def _github(path):
    parts = [p for p in path.split("/") if p]
    if len(parts) != 2:
        return None
    owner, repo = parts[0], _strip_git(parts[1])
    if not owner or not repo:
        return None
    return {"provider": "github", "owner": owner, "repo": repo, "slug": "%s/%s" % (owner, repo)}


def _azure(org, project, repo):
    # Azure DevOps percent-encodes names in its URLs (`My%20Project`), and az
    # wants them as written. `.git` is stripped by name, never by forbidding
    # dots: `web.app` is a legal repository name.
    org, project, repo = unquote(org), unquote(project), _strip_git(unquote(repo))
    if not (org and project and repo):
        return None
    return {"provider": "azure", "org": org, "project": project, "repo": repo,
            "slug": "%s/%s/%s" % (org, project, repo)}


def _split(url):
    """(host, path parts) of a remote URL, or None."""
    url = (url or "").strip()
    m = _HTTPS.match(url) or _SCP.match(url)
    if not m:
        return None
    return m.group(1).lower(), [p for p in m.group(2).strip("/").split("/") if p]


def _azure_git(org, parts):
    """`<project>/_git/<repo>`, or `_git/<repo>` for a repository named like its
    project (Azure DevOps leaves the project out of that URL)."""
    if len(parts) == 3 and parts[1] == "_git":
        return _azure(org, parts[0], parts[2])
    if len(parts) == 2 and parts[0] == "_git":
        return _azure(org, _strip_git(parts[1]), parts[1])
    return None


def parse_remote(url):
    """The forge a remote URL names, with its slug, or None.

    `{"provider": "github", "owner", "repo", "slug": "owner/repo"}` or
    `{"provider": "azure", "org", "project", "repo", "slug": "org/project/repo"}`.
    """
    split = _split(url)
    if not split:
        return None
    host, parts = split
    if host == "github.com":
        return _github("/".join(parts))
    if host == "dev.azure.com":
        # https://[<user>@]dev.azure.com/<org>/[<project>/]_git/<repo>
        if len(parts) in (3, 4):
            return _azure_git(parts[0], parts[1:])
        return None
    if host in ("ssh.dev.azure.com", "vs-ssh.visualstudio.com"):
        # git@ssh.dev.azure.com:v3/<org>/<project>/<repo>
        if len(parts) == 4 and parts[0] == "v3":
            return _azure(parts[1], parts[2], parts[3])
        return None
    if host.endswith(".visualstudio.com"):
        # https://<org>.visualstudio.com/[DefaultCollection/]<project>/_git/<repo>
        org = host[:-len(".visualstudio.com")]
        if not org or "." in org:
            return None
        if len(parts) in (3, 4) and parts[0].lower() == "defaultcollection":
            parts = parts[1:]           # the collection the old URLs still carry
        return _azure_git(org, parts)
    return None


def _azure_path(url):
    """The Azure DevOps coordinates in the PATH of a remote whose host is not
    Azure's (a mirror, a proxy), for `forge: azure`: the path's last parts read
    `<org>/<project>/_git/<repo>` or `v3/<org>/<project>/<repo>`. None when
    they do not: then there is nothing to hand to `az`."""
    split = _split(url)
    if not split:
        return None
    parts = split[1]
    if len(parts) >= 4 and parts[-2] == "_git":
        return _azure(parts[-4], parts[-3], parts[-1])
    if len(parts) >= 4 and parts[-4] == "v3":
        return _azure(parts[-3], parts[-2], parts[-1])
    return None


def _say(why, reason):
    """NO_VERDICT, with the reason nothing was answered appended to `why`."""
    if why is not None:
        why.append(str(reason))
    return NO_VERDICT


UNKNOWN_FORGE = ".daw/config.yml is invalid, so the forge it names is unknown."


def _configured(root, why=None):
    """`forge:` from `.daw/config.yml`: a name, None when unset, or NO_VERDICT
    when the file is invalid, its reader cannot be loaded, or git cannot say
    whose config this is."""
    try:
        import daw_config
    except ImportError:
        return _say(why, "daw_config.py, which reads the config, could not be loaded")
    try:
        return daw_config.forge(root)
    except daw_config.Invalid:
        return _say(why, UNKNOWN_FORGE)
    except ask.CouldNotAsk as could_not:
        return _say(why, could_not)


def resolve(root):
    """`github`, `azure`, or None: the configured forge first, then the origin
    remote's host. None (no remote, an unknown host, an invalid config) is no
    provider, which is not a verdict."""
    chosen = _configured(root)
    if chosen is NO_VERDICT:
        return None
    if chosen:
        return chosen
    try:
        remote = parse_remote(ask.remote_url(root, timeout=10))
    except ask.CouldNotAsk as why:
        ask.notice("which forge this repository is on is not known", why)
        return None
    return remote["provider"] if remote else None


def known(root):
    """Is there a forge DAW can ask behind `root`: the one `forge:` names, or
    the origin's own host? Then a question it does not answer decides nothing;
    on any other host there was nobody to ask. True when it cannot be told."""
    try:
        return bool(_configured(root)) or parse_remote(ask.remote_url(root, timeout=10)) is not None
    except ask.CouldNotAsk:
        return True


def _target(root, why=None):
    """(provider, remote) the questions go to, or None when nothing may be asked
    (the reason appended to `why`).

    Unlike `resolve`, an unknown host goes to `gh`: that is the path every
    remote took before this module, and GitHub Enterprise hosts live there.
    """
    chosen = _configured(root, why)
    if chosen is NO_VERDICT:
        return None
    try:
        url = ask.remote_url(root, timeout=10)
    except ask.CouldNotAsk as could_not:
        _say(why, could_not)
        return None
    remote = parse_remote(url)
    if not chosen:
        chosen = remote["provider"] if remote else "github"
    elif chosen == "azure" and remote is None:
        # A host that is not Azure's: its path may still carry the coordinates.
        remote = _azure_path(url)
    return chosen, remote


def slug_of(root, why=None):
    """The slug of `root`'s own repository on its forge, as `merged_pr_for`
    takes it, or None when its origin names none this module knows, or cannot
    be read (the reason appended to `why`)."""
    target = _target(root, why)
    return target[1]["slug"] if target and target[1] else None


# ── github ───────────────────────────────────────────────────────────────────

def _asked(argv, root, timeout, known=()):
    """`ask.py`'s answer to `argv`, whose first word is `gh` or `az`, in the
    environment of the question under way. Every value is checked before it
    gets here."""
    asker = {"gh": ask.gh, "az": ask.az}[argv[0]]
    return asker(root, *argv[1:], timeout=timeout, env=_ENV.get(), known=known)


def _json(got, empty="null", why=None):
    """The parsed stdout, or NO_VERDICT, with the reason appended to `why`.
    `empty` is what an empty stdout reads as: gh's callers always read it as
    `[]` / `{}`, and keep doing so."""
    if not got.asked:
        return _say(why, got.failure)
    try:
        return json.loads(got.out or empty)
    except ValueError:
        return _say(why, "`%s` answered something that is not JSON" % got.question)


def _gh_state(raw):
    state = str(raw or "").upper()
    return state if state in STATES else None


def _gh_list(root, branch, why=None):
    # `gh pr list --head`, never `gh pr view <branch>`: `view` takes a number, a
    # URL or a branch, so a branch named `123` resolved to PR #123, whatever it was.
    prs = _json(_asked(["gh", "pr", "list", "--head", branch, "--state", "all",
                        "--json", "number,state"], root, TIMEOUT), "[]", why)
    if prs is NO_VERDICT:
        return NO_VERDICT
    if not isinstance(prs, list) or not all(isinstance(p, dict) for p in prs):
        return _say(why, "`gh pr list` answered something that is not a list of pull requests")
    return [{"number": p.get("number"), "state": _gh_state(p.get("state")), "head": branch}
            for p in prs]


def _gh_view(root, number, why=None):
    # The receipt's number, checked as az's is: `gh pr view` also takes a URL
    # or a branch, and a value starting with `-` would read as a flag. ASCII
    # only: `isdigit()` alone says yes to `²` or an Arabic-Indic digit.
    if not (str(number).isascii() and str(number).isdigit()):
        return NO_VERDICT
    got = _asked(["gh", "pr", "view", str(number), "--json", "state,headRefName"],
                 root, TIMEOUT, (ask.GH_NO_PR,))
    if got.asked and not got.yes:
        return NO_VERDICT                # it answered: there is no such pull request
    pr = _json(got, "{}", why)
    if pr is NO_VERDICT:
        return NO_VERDICT
    if not isinstance(pr, dict) or not pr.get("state") or not pr.get("headRefName"):
        return _say(why, "`gh pr view` answered something that is not a pull request")
    return {"number": number, "state": _gh_state(pr.get("state")),
            "head": str(pr.get("headRefName"))}


def _gh_mine(root, limit, timeout):
    out, why = _gh_call(["gh", "pr", "list", "--author", "@me", "--state", "open",
                         # Explicit, because gh's default page size is its
                         # business and not ours. The count the boot prints is
                         # what the user acts on, so it has to be a count of
                         # the same thing every time.
                         "--limit", str(limit),
                         "--json", "number,title,headRefName,reviewDecision,updatedAt"],
                        root, timeout)
    if why:
        return None, why
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        return None, "gh returned something unparseable."
    if not isinstance(prs, list):
        return None, "gh returned something that is not a list of pull requests."
    return [p for p in prs if isinstance(p, dict)], None


# ── azure ────────────────────────────────────────────────────────────────────

def _az_org(remote):
    return "https://dev.azure.com/%s" % remote["org"]


def _az_safe(*values):
    """Every value reaches `az` as its own argv element, never through a shell;
    one that starts with `-` would still be read as a flag, so it is refused."""
    return all(isinstance(v, str) and v and not v.startswith("-") for v in values)


def _az_head(ref):
    ref = str(ref or "")
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def _az_state(pr):
    """`active` → OPEN; `completed` with a merge that succeeded → MERGED;
    `abandoned` → CLOSED. Any other combination is unknown (None), which the
    gate reads as no verdict, never as closed."""
    status = str(pr.get("status") or "").lower()
    if status == "active":
        return "OPEN"
    if status == "abandoned":
        return "CLOSED"
    if status == "completed" and str(pr.get("mergeStatus") or "").lower() == "succeeded":
        return "MERGED"
    return None


def _az_pr(pr):
    """A normalized PR, or None when `pr` is not the shape `az` answers with."""
    if not isinstance(pr, dict) or not isinstance(pr.get("pullRequestId"), int) \
            or not pr.get("status") or not pr.get("sourceRefName"):
        return None
    return {"number": pr["pullRequestId"], "state": _az_state(pr),
            "head": _az_head(pr.get("sourceRefName"))}


# `forge: azure` on a remote that is not Azure's: there is nothing to hand to `az`.
NOT_AZURE = ("`forge: azure` is set in .daw/config.yml and the origin remote names no Azure DevOps "
             "repository (its path ends in neither `<org>/<project>/_git/<repo>` nor "
             "`v3/<org>/<project>/<repo>`).")


def _az_list(root, remote, branch, why=None):
    if not remote or remote.get("provider") != "azure":
        return _say(why, NOT_AZURE)
    if not _az_safe(remote["org"], remote["project"], remote["repo"], branch):
        return _say(why, "the origin remote names an Azure DevOps repository az is not given")
    # `--detect false`: az never infers an organisation from the cwd's config.
    prs = _json(_asked(["az", "repos", "pr", "list", "--org", _az_org(remote),
                        "--project", remote["project"], "--repository", remote["repo"],
                        "--source-branch", "refs/heads/" + branch, "--status", "all",
                        "--top", "100", "--detect", "false", "-o", "json"], root, TIMEOUT),
                why=why)
    if prs is NO_VERDICT:
        return NO_VERDICT
    out = [_az_pr(p) for p in prs] if isinstance(prs, list) else [None]
    if any(p is None for p in out):
        return _say(why, "`az repos pr list` answered something that is not a list of pull "
                         "requests")
    return out


def _az_view(root, remote, number, why=None):
    if not remote or remote.get("provider") != "azure":
        return _say(why, NOT_AZURE)
    number = str(number)
    if not (number.isascii() and number.isdigit()) or not _az_safe(remote["org"]):
        return NO_VERDICT
    got = _asked(["az", "repos", "pr", "show", "--id", number, "--org", _az_org(remote),
                  "--detect", "false", "-o", "json"], root, TIMEOUT, (ask.AZ_NO_PR,))
    if got.asked and not got.yes:
        return NO_VERDICT                # it answered: there is no such pull request
    pr = _json(got, why=why)
    if pr is NO_VERDICT:
        return NO_VERDICT
    out = _az_pr(pr)
    if out is None:
        return _say(why, "`az repos pr show` answered something that is not a pull request")
    # An id is unique across the organisation, not the repository: a PR of
    # another repository is not this one's, as `gh pr view` would not find it.
    # Two projects of one organisation may each hold a repository of the same
    # name, so the project is compared too.
    repo = pr.get("repository") if isinstance(pr.get("repository"), dict) else {}
    name = repo.get("name")
    if name is not None and str(name).lower() != remote["repo"].lower():
        return NO_VERDICT
    project = repo.get("project").get("name") if isinstance(repo.get("project"), dict) else None
    if project is not None and str(project).lower() != remote["project"].lower():
        return NO_VERDICT
    return out


def _az_call(argv, root, timeout, known=()):
    """`(stdout, None)`, or `(None, why)` naming the question and the way it
    failed: a missing CLI, a timeout and a refusal are different sentences. A
    `known` "no" of the forge is `(None, what az said)`."""
    got = _asked(argv, root, timeout, known)
    if not got.asked:
        return None, "az: %s" % got.failure
    return (got.out, None) if got.yes else (None, got.err)


def _az_review(reviewers):
    """gh's `reviewDecision`, from the votes: a rejection or a wait (≤ −5) asks
    for changes; every required reviewer approving (≥ 5), with at least one
    approval, is approved; anything else has no decision yet."""
    votes = [r for r in reviewers if isinstance(r, dict) and isinstance(r.get("vote"), int)] \
        if isinstance(reviewers, list) else []
    if any(r["vote"] <= -5 for r in votes):
        return "CHANGES_REQUESTED"
    if any(r["vote"] >= 5 for r in votes) and \
            all(r["vote"] >= 5 for r in votes if r.get("isRequired")):
        return "APPROVED"
    return None


def _az_mine(root, remote, limit, timeout):
    if not remote or remote.get("provider") != "azure":
        return None, NOT_AZURE
    if not _az_safe(remote["org"], remote["project"], remote["repo"]):
        return None, "the origin remote names an Azure DevOps repository az is not given."
    # "Me" for az is the signed-in account. A PAT-only setup has none, and that
    # is a reason to say so, not an empty list.
    me, why = _az_call(["az", "account", "show", "--query", "user.name", "-o", "tsv"],
                       root, timeout)
    if why:
        return None, "az could not say who you are (`az account show`): " + why
    me = (me or "").strip()
    if not _az_safe(me):
        return None, "az could not say who you are (`az account show` named no user)."
    out, why = _az_call(["az", "repos", "pr", "list", "--org", _az_org(remote),
                         "--project", remote["project"], "--repository", remote["repo"],
                         "--creator", me, "--status", "active", "--top", str(limit),
                         "--detect", "false", "-o", "json"], root, timeout)
    if why:
        return None, why
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        return None, "az returned something unparseable."
    if not isinstance(prs, list):
        return None, "az returned something that is not a list of pull requests."
    mine = []
    for pr in prs:
        norm = _az_pr(pr)
        if norm is None:
            # Dropping it would print a count that is not the count of open PRs.
            return None, "az returned a pull request of a shape it should not."
        mine.append({"number": norm["number"], "title": pr.get("title"),
                     "headRefName": norm["head"],
                     "reviewDecision": _az_review(pr.get("reviewers"))})
    return mine, None


# ── the questions ────────────────────────────────────────────────────────────

def pr_list_by_head(root, branch, env=None, why=None):
    """The PRs whose source branch is `branch`, any state, as
    `[{"number", "state": OPEN|MERGED|CLOSED|None, "head"}]`, or NO_VERDICT,
    with the reason it could not be asked appended to `why`."""
    with _using(env):
        target = _target(root, why)
        if target is None:
            return NO_VERDICT
        provider, remote = target
        if provider == "azure":
            return _az_list(root, remote, branch, why)
        return _gh_list(root, branch, why)


def pr_view(root, number, env=None, why=None):
    """PR `number` as `{"number", "state", "head"}`, or NO_VERDICT, with the
    reason it could not be asked appended to `why`: a number that is not one,
    that the forge has nothing under, or that is another repository's pull
    request, is no such reason."""
    with _using(env):
        target = _target(root, why)
        if target is None:
            return NO_VERDICT
        provider, remote = target
        if provider == "azure":
            return _az_view(root, remote, number, why)
        return _gh_view(root, number, why)


# ── a file of another repository (#100) ──────────────────────────────────────
#
# The workspace's `.daw/config.yml` is read from the forge, at the commit the
# default branch points at. Three answers again: `{"text", "sha"}`, with
# `text: None` only when the forge says the file is not there (gh's `HTTP 404`,
# az's `TF401174`), or NO_VERDICT for anything else. A failure is never read as
# an empty file: an empty organization level would drop every rule it sets.

_PATH = re.compile(r"^[A-Za-z0-9._/-]+$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
# A GitHub owner or repository name: no `/`, no leading `-` or `.`, so no `..`.
_GH_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# A GitHub repository name, which may start with `.` (`.github`), never `-`,
# and is never `.` or `..`: a name the forge lists is one it can be asked for.
_GH_REPO = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]*$")


def _gh_repo_ok(name):
    return bool(_GH_REPO.match(name)) and name not in (".", "..")


def _gh_slug_ok(slug):
    """True for an `owner/repo` gh may be given: the owner as `_GH_PART`, the
    repository as GitHub names it, `.github` included."""
    parts = slug.split("/") if isinstance(slug, str) else []
    return (len(parts) == 2 and bool(_GH_PART.match(parts[0])) and ".." not in parts[0]
            and _gh_repo_ok(parts[1]))
# Far above any config file; a file past it is not one (`daw_config.MAX_BYTES`).
MAX_FILE_BYTES = 64 * 1024


def _safe_path(path):
    return (isinstance(path, str) and bool(_PATH.match(path)) and not path.startswith(("-", "/"))
            and ".." not in path.split("/"))


def _gh_api(argv, cwd, *absent):
    """`(stdout, None)`, `(None, "absent")` on gh's HTTP 404 (or on another
    `absent` answer of this question), or `(None, why)`."""
    got = _asked(["gh", "api", *argv], cwd, TIMEOUT, (ask.HTTP_404,) + absent)
    if not got.asked:
        return None, str(got.failure)
    return (got.out, None) if got.yes else (None, "absent")


def _gh_head(slug, cwd, why=None):
    """`{"sha", "branch"}` of the default branch GitHub names, or NO_VERDICT
    (the reason appended to `why`). The branch is the forge's, never `main`."""
    if not _gh_slug_ok(slug):
        return _say(why, "`%s` is not owner/repo" % slug)
    raw, err = _gh_api(["repos/%s" % slug], cwd)
    try:
        branch = json.loads(raw).get("default_branch") if raw is not None else None
    except (ValueError, AttributeError):
        branch = None
    if not (isinstance(branch, str) and branch and _az_safe(branch)
            and re.match(r"^[A-Za-z0-9._/-]+$", branch)):
        return _say(why, "%s: gh named no default branch (%s)"
                    % (slug, "not found" if err == "absent" else err or "malformed answer"))
    raw, err = _gh_api(["repos/%s/commits/%s" % (slug, branch), "--jq", ".sha"], cwd)
    sha = (raw or "").strip()
    if not _SHA.match(sha):
        return _say(why, "%s: gh named no head commit of `%s` (%s)"
                    % (slug, branch, err or "malformed answer"))
    return {"sha": sha, "branch": branch}


def _gh_file(slug, path, cwd):
    head = _gh_head(slug, cwd)
    if head is NO_VERDICT:
        return NO_VERDICT
    sha = head["sha"]
    raw, why = _gh_api(["repos/%s/contents/%s?ref=%s" % (slug, path, sha)], cwd)
    if why == "absent":
        return {"text": None, "sha": sha}
    if raw is None:
        return NO_VERDICT
    try:
        data = json.loads(raw)
    except ValueError:
        return NO_VERDICT
    if not isinstance(data, dict) or data.get("type") != "file" \
            or data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
        return NO_VERDICT
    return _decoded(data["content"], sha)


def _decoded(content, sha):
    import base64
    import binascii
    try:
        blob = base64.b64decode(content.encode("ascii"), validate=False)
        if len(blob) > MAX_FILE_BYTES:
            return NO_VERDICT
        return {"text": blob.decode("utf-8"), "sha": sha}
    except (ValueError, binascii.Error, UnicodeError):
        return NO_VERDICT


def _az_file(slug, path, cwd):
    parts = slug.split("/")
    if len(parts) != 3 or not _az_safe(*parts):
        return NO_VERDICT
    org, project, repo = parts
    remote = {"org": org}
    common = ["--org", _az_org(remote), "--detect", "false", "-o", "json"]
    branch = _az_default_branch(project, repo, common, cwd)
    if branch is NO_VERDICT:
        return NO_VERDICT
    out, why = _az_call(["az", "devops", "invoke", "--area", "git", "--resource", "items",
                         "--route-parameters", "project=%s" % project, "repositoryId=%s" % repo,
                         "--query-parameters", "path=/%s" % path,
                         "versionDescriptor.version=%s" % branch,
                         "versionDescriptor.versionType=branch", "includeContent=true",
                         *common], cwd, TIMEOUT, (ask.AZ_NO_ITEM,))
    if why is not None:
        if ask.AZ_NO_ITEM.search(why):
            # The item is not there; the commit it is absent at is the branch's.
            return _az_absent(project, repo, branch, common, cwd)
        return NO_VERDICT
    try:
        data = json.loads(out)
    except ValueError:
        return NO_VERDICT
    if not isinstance(data, dict) or not isinstance(data.get("content"), str) \
            or not _SHA.match(str(data.get("commitId") or "")):
        return NO_VERDICT
    if len(data["content"].encode("utf-8")) > MAX_FILE_BYTES:
        return NO_VERDICT
    return {"text": data["content"], "sha": data["commitId"]}


def _az_default_branch(project, repo, common, cwd, why=None):
    """The default branch `az repos show` names, or NO_VERDICT (the reason
    appended to `why`). The branch is the forge's, never a guessed `main`."""
    out, err = _az_call(["az", "repos", "show", "--repository", repo, "--project", project,
                         *common], cwd, TIMEOUT)
    try:
        branch = _az_head(json.loads(out).get("defaultBranch")) if err is None else None
    except (ValueError, AttributeError, TypeError):
        branch = None
    if not (branch and _az_safe(branch)):
        return _say(why, "%s/%s: az named no default branch (%s)"
                    % (project, repo, err or "malformed answer"))
    return branch


def _az_ref(project, repo, branch, common, cwd, why=None):
    """The commit `refs/heads/<branch>` points at, or NO_VERDICT."""
    out, err = _az_call(["az", "repos", "ref", "list", "--repository", repo,
                         "--project", project, "--filter", "heads/%s" % branch, *common],
                        cwd, TIMEOUT)
    try:
        refs = json.loads(out) if err is None else None
    except ValueError:
        refs = None
    if not isinstance(refs, list):
        return _say(why, "%s/%s: az named no head of `%s` (%s)"
                    % (project, repo, branch, err or "malformed answer"))
    for ref in refs:
        if isinstance(ref, dict) and ref.get("name") == "refs/heads/%s" % branch \
                and _SHA.match(str(ref.get("objectId") or "")):
            return ref["objectId"]
    return _say(why, "%s/%s: az named no head of `%s`" % (project, repo, branch))


def _az_absent(project, repo, branch, common, cwd):
    """`text: None` at the branch's commit, or NO_VERDICT when it cannot be named."""
    sha = _az_ref(project, repo, branch, common, cwd)
    if sha is NO_VERDICT:
        return NO_VERDICT
    return {"text": None, "sha": sha}


def file_at_default(slug, path, cwd=None, env=None):
    """The text of `path` in repository `slug` at its default branch, and the
    commit it was read at: `{"text": str|None, "sha"}`, or NO_VERDICT.

    `slug` is the forge's own form: `owner/repo` is GitHub (`gh api`),
    `org/project/repo` is Azure DevOps (`az`). `text` is None only when the
    forge says the file is absent at that commit; a missing or failing CLI, a
    timeout, a malformed answer or a slug of another shape is NO_VERDICT.
    """
    with _using(env):
        if not isinstance(slug, str) or not _safe_path(path):
            return NO_VERDICT
        cwd = cwd or os.getcwd()
        n = len(slug.split("/"))
        if n == 2:
            return _gh_file(slug, path, cwd)
        if n == 3:
            return _az_file(slug, path, cwd)
        return NO_VERDICT


# A commit the forge says it does not have (#105): an answer, not a failure.
# `daw verify` names the SHA a ticket recorded for its workspace, and a forge
# that answers "no such commit" says the record names nothing real; one that
# cannot be asked says nothing, which is NO_VERDICT.
NO_COMMIT = object()


def _gh_file_at(slug, path, sha, cwd):
    if not _gh_slug_ok(slug):
        return NO_VERDICT
    # GitHub answers 404 both for a commit it lacks and for a repository the
    # token cannot see (a private workspace under `github.token`): only once
    # the repository answers does a 404 on the commit mean "no such commit".
    raw, why = _gh_api(["repos/%s" % slug], cwd)
    if raw is None:
        return NO_VERDICT
    raw, why = _gh_api(["repos/%s/commits/%s" % (slug, sha), "--jq", ".sha"], cwd, ask.HTTP_422)
    if why == "absent":
        return NO_COMMIT
    if raw is None or raw.strip() != sha:
        return NO_VERDICT
    raw, why = _gh_api(["repos/%s/contents/%s?ref=%s" % (slug, path, sha)], cwd)
    if why == "absent":
        return {"text": None, "sha": sha}
    if raw is None:
        return NO_VERDICT
    try:
        data = json.loads(raw)
    except ValueError:
        return NO_VERDICT
    if not isinstance(data, dict) or data.get("type") != "file" \
            or data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
        return NO_VERDICT
    return _decoded(data["content"], sha)


def _az_file_at(slug, path, sha, cwd):
    parts = slug.split("/")
    if len(parts) != 3 or not _az_safe(*parts):
        return NO_VERDICT
    org, project, repo = parts
    common = ["--org", _az_org({"org": org}), "--detect", "false", "-o", "json"]
    out, why = _az_call(["az", "devops", "invoke", "--area", "git", "--resource", "items",
                         "--route-parameters", "project=%s" % project, "repositoryId=%s" % repo,
                         "--query-parameters", "path=/%s" % path,
                         "versionDescriptor.version=%s" % sha,
                         "versionDescriptor.versionType=commit", "includeContent=true",
                         *common], cwd, TIMEOUT, (ask.AZ_NO_ITEM, ask.AZ_NO_VERSION))
    if why is not None:
        if ask.AZ_NO_VERSION.search(why):
            return NO_COMMIT            # the version (this commit) cannot be resolved
        if ask.AZ_NO_ITEM.search(why):
            return {"text": None, "sha": sha}
        return NO_VERDICT
    try:
        data = json.loads(out)
    except ValueError:
        return NO_VERDICT
    if not isinstance(data, dict) or not isinstance(data.get("content"), str) \
            or str(data.get("commitId") or "") != sha:
        return NO_VERDICT
    if len(data["content"].encode("utf-8")) > MAX_FILE_BYTES:
        return NO_VERDICT
    return {"text": data["content"], "sha": sha}


def file_at_commit(slug, path, sha, cwd=None, env=None):
    """The text of `path` in repository `slug` at commit `sha`:
    `{"text": str|None, "sha"}`, NO_COMMIT when the forge says the commit is
    not there, or NO_VERDICT.

    The same three answers as `file_at_default`, asked at a commit rather than
    the default branch, and one more: `text` is None only when the forge says
    the file is absent at that commit. `sha` is 40 hex characters and `path`
    passes `_safe_path`, or nothing is asked.
    """
    with _using(env):
        if not isinstance(slug, str) or not _safe_path(path) \
                or not isinstance(sha, str) or not _SHA.match(sha):
            return NO_VERDICT
        cwd = cwd or os.getcwd()
        n = len(slug.split("/"))
        if n == 2:
            return _gh_file_at(slug, path, sha, cwd)
        if n == 3:
            return _az_file_at(slug, path, sha, cwd)
        return NO_VERDICT


# ── a merged pull request of another repository (#107) ───────────────────────
#
# A family's part is `done` only once the forge says a pull request whose
# branch names the ticket merged in that part's repository. Three answers: its
# number, None when the forge answered and none did, or NO_VERDICT (the CLI's
# reason appended to `why`). A failure is never read as "none". `merges_of` (#157)
# lists them all, each with the commit it left, for what has to look at every one.

_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# Listing up to 1000 merged pull requests takes longer than a single read.
MERGED_TIMEOUT = 60


def _slug_ok(slug):
    parts = slug.split("/") if isinstance(slug, str) else []
    return len(parts) in (2, 3) and all(_GH_PART.match(p) and ".." not in p for p in parts)


def _names(ticket, head):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import daw_branch
    return daw_branch.ticket_names_branch(ticket, head)


def _gh_merged_page(slug, narrowing, cwd, why, more=""):
    """One page of the merged pull requests of `slug`, as gh gives them, or
    NO_VERDICT. `more` is what else is asked of each, as `,mergeCommit`."""
    out, err = _gh_call(["gh", "pr", "list", "--repo", slug, "--state", "merged", *narrowing,
                         "--json", "number,headRefName,state" + more], cwd, MERGED_TIMEOUT)
    if err:
        return _say(why, err)
    try:
        prs = json.loads(out or "[]")
    except ValueError:
        return _say(why, "gh answered something that is not JSON.")
    if not isinstance(prs, list) or not all(isinstance(p, dict) for p in prs):
        return _say(why, "gh answered something that is not a list of pull requests.")
    return prs


def _gh_naming(prs, ticket):
    """Those of `prs` that merged, from a branch that names `ticket`."""
    return [pr for pr in prs if str(pr.get("state") or "").upper() == "MERGED"
            and _names(ticket, pr.get("headRefName"))]


def _gh_pages(ticket):
    # Narrowed by `head:` first; GitHub does not promise that `head:` matches a
    # prefix of the branch, so the last 1000 merged pull requests are the second
    # page. The matcher has the last word.
    return (["--search", "head:%s" % ticket, "--limit", "100"], ["--limit", "1000"])


def _gh_merged_for(slug, ticket, cwd, why):
    for narrowing in _gh_pages(ticket):      # the second only when the first has none
        prs = _gh_merged_page(slug, narrowing, cwd, why)
        if prs is NO_VERDICT:
            return NO_VERDICT
        for pr in _gh_naming(prs, ticket):
            if not isinstance(pr.get("number"), int):
                return _say(why, "gh answered a pull request with no number.")
            return pr["number"]
    return None


def _gh_merges_of(slug, ticket, cwd, why):
    found = {}
    for narrowing in _gh_pages(ticket):      # both: one alone may lack a merge
        prs = _gh_merged_page(slug, narrowing, cwd, why, ",mergeCommit")
        if prs is NO_VERDICT:
            return NO_VERDICT
        for pr in _gh_naming(prs, ticket):
            if not isinstance(pr.get("number"), int):
                return _say(why, "gh answered a pull request with no number.")
            found[pr["number"]] = pr.get("mergeCommit")
    return _with_commits(found, "oid", "gh", why)


def _az_merged_page(slug, ticket, cwd, why):
    # `--source-branch` matches a whole ref, never a prefix, so the completed
    # pull requests are listed and filtered here: a merge that succeeded, from
    # a branch the matcher says names the ticket.
    org, project, repo = slug.split("/")
    if not _az_safe(org, project, repo, ticket):
        return _say(why, "`%s` cannot be handed to az" % slug)
    out, err = _az_call(["az", "repos", "pr", "list", "--org", _az_org({"org": org}),
                         "--project", project, "--repository", repo, "--status", "completed",
                         "--top", "1000", "--detect", "false", "-o", "json"], cwd,
                        MERGED_TIMEOUT)
    if err:
        return _say(why, err)
    try:
        prs = json.loads(out or "")
    except ValueError:
        return _say(why, "az answered something that is not JSON.")
    if not isinstance(prs, list):
        return _say(why, "az answered something that is not a list of pull requests.")
    return prs


def _az_naming(prs, ticket, why):
    """`(number, the pull request)` of each of `prs` that merged, from a branch
    that names `ticket`; NO_VERDICT in its place, and no more, at one of a
    shape it should not have."""
    for pr in prs:
        norm = _az_pr(pr)
        if norm is None:
            yield _say(why, "az answered a pull request of a shape it should not."), None
            return
        if norm["state"] == "MERGED" and _names(ticket, norm["head"]):
            yield norm["number"], pr


def _az_merged_for(slug, ticket, cwd, why):
    prs = _az_merged_page(slug, ticket, cwd, why)
    if prs is NO_VERDICT:
        return NO_VERDICT
    return next((number for number, _ in _az_naming(prs, ticket, why)), None)


def _az_merges_of(slug, ticket, cwd, why):
    prs = _az_merged_page(slug, ticket, cwd, why)
    if prs is NO_VERDICT:
        return NO_VERDICT
    found = {}
    for number, pr in _az_naming(prs, ticket, why):
        if number is NO_VERDICT:
            return NO_VERDICT
        found[number] = pr.get("lastMergeCommit")
    return _with_commits(found, "commitId", "az", why)


def _with_commits(found, key, cli, why):
    """`{number: what the forge says of its merge commit}` as `merges_of` gives
    it, the commit being under `key`; NO_VERDICT when one names none."""
    out = []
    for number, commit in sorted(found.items()):
        sha = commit.get(key) if isinstance(commit, dict) else None
        if not isinstance(sha, str) or not _SHA.match(sha):
            return _say(why, "%s named no merge commit of the merged pull request #%s."
                        % (cli, number))
        out.append({"number": number, "commit": sha})
    return out


def _merged_asked(slug, ticket, cwd, why, gh, az):
    """What `gh` or `az`, picked by the shape of `slug`, says of the merges of
    `ticket`. A slug or a ticket of another shape is NO_VERDICT, and asks nothing."""
    if not _slug_ok(slug):
        return _say(why, "`%s` is not owner/repo or org/project/repo" % (slug,))
    if not (isinstance(ticket, str) and _TICKET.match(ticket)):
        return _say(why, "`%s` is not a ticket ID" % (ticket,))
    return (gh if len(slug.split("/")) == 2 else az)(slug, ticket, cwd or os.getcwd(), why)


def merged_pr_for(slug, ticket, cwd=None, why=None):
    """The number of a merged pull request in repository `slug` whose branch
    names `ticket` (`daw_branch.ticket_names_branch`), None when the forge
    says there is none, or NO_VERDICT, with the reason appended to `why`.

    `slug` picks the forge, as `file_at_default` does: `owner/repo` is GitHub
    (`gh pr list --repo`), `org/project/repo` is Azure DevOps (`az repos pr
    list`)."""
    return _merged_asked(slug, ticket, cwd, why, _gh_merged_for, _az_merged_for)


def merges_of(slug, ticket, cwd=None, why=None):
    """Every merged pull request in repository `slug` whose branch names
    `ticket`, as `[{"number": int, "commit": <40 hex>}]` by number: [] when the
    forge says there is none, or NO_VERDICT, with the reason appended to `why`.

    `slug` picks the forge, and the branch is matched, as in `merged_pr_for`.
    `commit` is the one the merge left on its target branch; a merge the forge
    gives no commit for is NO_VERDICT, never a shorter list."""
    return _merged_asked(slug, ticket, cwd, why, _gh_merges_of, _az_merges_of)


# ── a repository's head, the repositories of an owner, a whole tree (#90) ────
#
# The family's reads (`family_impact`, `family_catalog --sweep`) ask these, on
# GitHub and on Azure DevOps alike, by the slug's shape as `file_at_default`
# does. Each answers a value or NO_VERDICT, with the reason appended to `why`:
# a failure is never an empty list, an empty tree or a guessed `main`.

# Listing an organisation and downloading a tree take longer than one read.
LIST_TIMEOUT = 300
TREE_TIMEOUT = 300
# The declared uncompressed size past which an archive is refused unread.
MAX_TREE_BYTES = 2 * 1024 ** 3
ESCAPE = "the archive tried to write outside the sweep"


def _az_slug(slug):
    """(org, project, repo) of an `org/project/repo` slug az may be given, or None.
    Azure DevOps names may hold spaces (`My Project`), as `file_at_default` takes."""
    parts = slug.split("/") if isinstance(slug, str) else []
    if len(parts) != 3 or not _az_safe(*parts) or any(p in (".", "..") for p in parts):
        return None
    return tuple(parts)


def _shape(slug):
    """2 for an `owner/repo` gh may be given, 3 for an `org/project/repo` az
    may be given, None for anything else: nothing is asked."""
    parts = slug.split("/") if isinstance(slug, str) else []
    if _gh_slug_ok(slug):
        return 2
    if _az_slug(slug) is not None:
        return 3
    return None


def head_at_default(slug, cwd=None, env=None, why=None):
    """`{"sha": <40 hex>, "branch": <default branch>}` of repository `slug`,
    or NO_VERDICT. `owner/repo` is GitHub, `org/project/repo` Azure DevOps;
    the branch is whatever the forge names as its default."""
    with _using(env):
        shape = _shape(slug)
        if shape is None:
            return _say(why, "`%s` is not owner/repo or org/project/repo" % (slug,))
        cwd = cwd or os.getcwd()
        if shape == 2:
            return _gh_head(slug, cwd, why)
        org, project, repo = _az_slug(slug)
        common = ["--org", _az_org({"org": org}), "--detect", "false", "-o", "json"]
        branch = _az_default_branch(project, repo, common, cwd, why)
        if branch is NO_VERDICT:
            return NO_VERDICT
        sha = _az_ref(project, repo, branch, common, cwd, why)
        if sha is NO_VERDICT:
            return NO_VERDICT
        return {"sha": sha, "branch": branch}


def _gh_repos(owner, cwd, why):
    if not _GH_PART.match(owner):
        return _say(why, "`%s` is not a GitHub organisation or user" % owner)
    of = lambda kind: _asked(["gh", "api", "%s/%s/repos" % (kind, owner), "--paginate",
                              "--jq", ".[].name"], cwd, LIST_TIMEOUT, (ask.HTTP_404,))
    got = of("orgs")
    if got.asked and not got.yes:        # no such organisation: a user, then
        got = of("users")
    if not got.asked or not got.yes:
        return _say(why, "gh could not list %s's repositories (%s)"
                    % (owner, got.said if got.asked else got.failure))
    names = [n.strip() for n in got.out.splitlines() if n.strip()]
    if not all(_gh_repo_ok(n) for n in names):
        return _say(why, "gh listed %s's repositories in a shape it should not" % owner)
    return sorted(set(names))


def _az_repos(org, project, cwd, why):
    if not _az_safe(org, project):
        return _say(why, "`%s/%s` cannot be handed to az" % (org, project))
    out, err = _az_call(["az", "repos", "list", "--project", project,
                         "--org", _az_org({"org": org}),
                         "--detect", "false", "-o", "json"], cwd, LIST_TIMEOUT)
    if err:
        return _say(why, "az could not list %s/%s's repositories (%s)" % (org, project, err))
    try:
        repos = json.loads(out or "")
    except ValueError:
        return _say(why, "az listed %s/%s's repositories as something that is not JSON"
                    % (org, project))
    if not isinstance(repos, list):
        return _say(why, "az listed %s/%s's repositories as something that is not a list"
                    % (org, project))
    names = []
    for repo in repos:
        name = repo.get("name") if isinstance(repo, dict) else None
        if not (isinstance(name, str) and name.strip()):
            # Dropping it would sweep a smaller project in green.
            return _say(why, "az listed a repository of %s/%s with no name" % (org, project))
        # A disabled repository cannot be read, so it is no member of the
        # sweep: listed, it came back as an outage that is not one.
        if repo.get("isDisabled") is True:
            continue
        names.append(name)
    return sorted(set(names))


def repos_of(owner, cwd=None, env=None, why=None):
    """The sorted names of every repository of `owner`, or NO_VERDICT.

    `owner` is a GitHub organisation or user (`acme`), or an Azure DevOps
    `org/project`. A malformed answer, or an entry with no name, is
    NO_VERDICT, never a shorter list."""
    with _using(env):
        cwd = cwd or os.getcwd()
        parts = owner.split("/") if isinstance(owner, str) else []
        if len(parts) == 1 and parts[0]:
            return _gh_repos(parts[0], cwd, why)
        if len(parts) == 2:
            return _az_repos(parts[0], parts[1], cwd, why)
        return _say(why, "`%s` is neither a GitHub owner nor an Azure DevOps org/project"
                    % (owner,))


# ── what a repository is, and the family map it holds (#294) ─────────────────
#
# The map, `families.yml`, names private repositories, so who writes or reads it
# asks first whether its own repository is public. Three answers again: what the
# forge says, None when it says there is no such repository, or NO_VERDICT. An
# unknown visibility is never read as private. GitHub answers 404 for a
# repository this login cannot see too, and Azure DevOps has one error for both:
# None is "is not there, or this login cannot see it".

MAP_FILE = "families.yml"
NO_REPO = "is not there, or this login cannot see it"


def _gh_facts(slug, cwd, why):
    raw, err = _gh_api(["repos/%s" % slug], cwd)
    if err == "absent":
        return None
    if raw is None:
        return _say(why, err)
    try:
        repo = json.loads(raw)
    except ValueError:
        repo = None
    if not isinstance(repo, dict):
        return _say(why, "%s: gh answered something that is not a repository" % slug)
    seen, private = repo.get("visibility"), repo.get("private")
    # `visibility` has a third value, `internal`, which `private` says too. A
    # GitHub Enterprise of before it has `private` alone.
    public = {"public": True, "private": False, "internal": False}.get(seen) \
        if isinstance(seen, str) else None
    if seen is None and isinstance(private, bool):
        public = not private
    if public is None or (isinstance(private, bool) and private is public):
        return _say(why, "%s: gh did not say whether it is public" % slug)
    if not isinstance(repo.get("fork"), bool):
        return _say(why, "%s: gh did not say whether it is a fork" % slug)
    parent = repo.get("parent")
    if parent is not None:
        parent = parent.get("full_name") if isinstance(parent, dict) else ""
        if not _gh_slug_ok(parent):
            return _say(why, "%s: gh named its parent in a shape it should not" % slug)
    return {"public": public, "fork": repo["fork"], "parent": parent if repo["fork"] else None}


def _az_facts(slug, cwd, why):
    org, project, name = _az_slug(slug)
    got = _asked(["az", "devops", "invoke", "--area", "git", "--resource", "repositories",
                  "--route-parameters", "project=%s" % project, "repositoryId=%s" % name,
                  "--query-parameters", "includeParent=true",
                  "--org", _az_org({"org": org}), "--detect", "false", "-o", "json"],
                 cwd, TIMEOUT, (ask.AZ_NO_REPO,))
    if not got.asked:
        return _say(why, got.failure)
    if not got.yes:
        return None
    try:
        repo = json.loads(got.out)
    except ValueError:
        repo = None
    if not isinstance(repo, dict):
        return _say(why, "%s: az answered something that is not a repository" % slug)
    of = repo.get("project") if isinstance(repo.get("project"), dict) else {}
    seen = of.get("visibility")
    public = {"public": True, "private": False}.get(seen) if isinstance(seen, str) else None
    if public is None:
        return _say(why, "%s: az did not say whether its project is public" % slug)
    # Azure DevOps leaves `isFork` out of a repository that is none.
    fork, parent = repo.get("isFork"), repo.get("parentRepository")
    if fork is None:
        fork = parent is not None
    if not isinstance(fork, bool):
        return _say(why, "%s: az did not say whether it is a fork" % slug)
    if parent is not None:
        home = parent.get("project") if isinstance(parent, dict) else None
        # A fork is in its parent's organisation: Azure DevOps makes no other.
        parent = "%s/%s/%s" % (org, home.get("name"), parent.get("name")) \
            if isinstance(home, dict) and home.get("name") and parent.get("name") else ""
        if _az_slug(parent) is None:
            return _say(why, "%s: az named its parent in a shape it should not" % slug)
    return {"public": public, "fork": fork, "parent": parent if fork else None}


def repo_facts(slug, cwd=None, env=None, why=None):
    """`{"public": bool, "fork": bool, "parent": slug or None}` of repository
    `slug`, None when the forge answers that it is not there (or that this
    login cannot see it: the forges do not tell the two apart), or NO_VERDICT,
    with the reason appended to `why`, for any other failure and for a
    visibility the forge does not say."""
    with _using(env):
        shape = _shape(slug)
        if shape is None:
            return _say(why, "`%s` is not owner/repo or org/project/repo" % (slug,))
        return (_gh_facts if shape == 2 else _az_facts)(slug, cwd or os.getcwd(), why)


def map_file(slug, sha=None, cwd=None, env=None, why=None):
    """The family map repository `slug` holds: `{"status", "text", "sha",
    "public"}`, or NO_VERDICT with the reason appended to `why`.

    `status` is `found`, `no-file` (the repository has no `families.yml` at
    that commit: `text` is None) or `no-repo` (`repo_facts` said None: the
    other three are None). It is read at `sha`, else at the default branch's
    head, and `sha` is the commit it was read at. A commit the forge does not
    have, and a file over MAX_FILE_BYTES, are NO_VERDICT."""
    if sha is not None and not (isinstance(sha, str) and _SHA.fullmatch(sha)):
        return _say(why, "`%s` is not a commit" % (sha,))
    facts = repo_facts(slug, cwd, env, why)
    if facts is NO_VERDICT:
        return NO_VERDICT
    if facts is None:
        return {"status": "no-repo", "text": None, "sha": None, "public": None}
    got = file_at_default(slug, MAP_FILE, cwd, env) if sha is None \
        else file_at_commit(slug, MAP_FILE, sha, cwd, env)
    if got is NO_COMMIT:
        return _say(why, "%s has no commit %s" % (slug, sha))
    if got is NO_VERDICT:
        return _say(why, "%s: the forge did not give its %s (no answer, a file over %d KiB or not "
                         "UTF-8, or a repository with no commit yet)"
                    % (slug, MAP_FILE, MAX_FILE_BYTES // 1024))
    return {"status": "no-file" if got["text"] is None else "found", "text": got["text"],
            "sha": got["sha"], "public": facts["public"]}


def _inside(root, name):
    """Whether archive member `name`, unpacked under `root`, stays there.
    An absolute name, a `..` or a symlinked directory all resolve outside."""
    target = os.path.realpath(os.path.join(root, name))
    return target == root or target.startswith(root + os.sep)


def _copy(src, target, budget):
    """Copy `src` to `target`, refusing to write past `budget` bytes. The bytes
    written, or None past the budget."""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    written = 0
    with open(target, "wb") as fh:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                return written
            written += len(chunk)
            if written > budget:
                return None
            fh.write(chunk)


def _untar(path, dest, why):
    import tarfile
    root = os.path.realpath(dest)
    with tarfile.open(path, mode="r:*") as tf:
        members = tf.getmembers()
        if sum(m.size for m in members if m.isfile()) > MAX_TREE_BYTES:
            return _say(why, "the archive declares more than %d bytes" % MAX_TREE_BYTES)
        keep = []
        for m in members:
            if not _inside(root, m.name):
                return _say(why, ESCAPE)
            if m.issym() or m.islnk():
                continue
            if m.isdir() or m.isfile():
                keep.append(m)
        budget = MAX_TREE_BYTES
        for m in keep:
            target = os.path.join(root, m.name)
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            got = _copy(tf.extractfile(m), target, budget)
            if got is None:
                return _say(why, "the archive unpacks past %d bytes" % MAX_TREE_BYTES)
            budget -= got
    tops = [d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))]
    if len(tops) != 1:
        return _say(why, "the tarball did not unpack into one directory")
    return os.path.join(root, tops[0])


def _zip_link(info):
    mode = (info.external_attr >> 16) & 0o170000
    return mode == 0o120000


def _unzip(path, dest, why):
    import zipfile
    root = os.path.realpath(dest)
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if sum(i.file_size for i in infos) > MAX_TREE_BYTES:
            return _say(why, "the archive declares more than %d bytes" % MAX_TREE_BYTES)
        keep = []
        for info in infos:
            if not _inside(root, info.filename):
                return _say(why, ESCAPE)
            if _zip_link(info):
                continue
            keep.append(info)
        budget = MAX_TREE_BYTES
        for info in keep:
            target = os.path.join(root, info.filename)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            with zf.open(info) as src:
                got = _copy(src, target, budget)
            if got is None:
                return _say(why, "the archive unpacks past %d bytes" % MAX_TREE_BYTES)
            budget -= got
    return root


def _unpack(kind, path, dest, why):
    """The directory holding the tree, or NO_VERDICT. A member that escapes
    `dest` fails the whole extraction before anything is written."""
    try:
        if kind == "zip":
            return _unzip(path, dest, why)
        return _untar(path, dest, why)
    except Exception as exc:                                  # noqa: BLE001
        return _say(why, "unreadable archive: %s" % str(exc)[:120])


def _gh_tarball(slug, sha, archive, cwd, why):
    if not _gh_slug_ok(slug):
        return _say(why, "`%s` is not owner/repo" % slug)
    try:
        # Straight to the file, never through memory: a tarball can be as large
        # as MAX_TREE_BYTES, which `tree_at` checks on the file once it is here.
        with open(archive, "wb") as fh:
            got = ask.gh(cwd, "api", "repos/%s/tarball/%s" % (slug, sha), to=fh,
                         timeout=TREE_TIMEOUT, env=_ENV.get())
        empty = got.asked and not os.path.getsize(archive)
    except OSError as exc:
        return _say(why, "gh could not send %s's tarball (%s)" % (slug, type(exc).__name__))
    if not got.asked or empty:
        return _say(why, "gh did not send %s's tarball (%s)"
                    % (slug, "it sent an empty one" if empty else got.failure))
    return "tar"


def _az_zip(slug, sha, archive, cwd, why):
    parts = _az_slug(slug)
    if parts is None:
        return _say(why, "`%s` cannot be handed to az" % slug)
    org, project, repo = parts
    out, err = _az_call(["az", "devops", "invoke", "--area", "git", "--resource", "items",
                         "--route-parameters", "project=%s" % project, "repositoryId=%s" % repo,
                         "--query-parameters", "path=/", "recursionLevel=full",
                         "versionDescriptor.version=%s" % sha,
                         "versionDescriptor.versionType=commit",
                         "$format=zip", "download=true",
                         "--accept-media-type", "application/zip", "--out-file", archive,
                         "--org", _az_org({"org": org}), "--detect", "false"],
                        cwd, TREE_TIMEOUT)
    if err:
        return _say(why, "az did not export %s's tree (%s)" % (slug, err))
    if not os.path.isfile(archive) or not os.path.getsize(archive):
        return _say(why, "az exported no zip of %s" % slug)
    return "zip"


def tree_at(slug, sha, dest, cwd=None, env=None, why=None):
    """Unpack repository `slug`'s tree at commit `sha` into the scratch
    directory `dest`, and return the directory that holds the tree, or
    NO_VERDICT.

    GitHub sends a tarball (`gh api repos/<slug>/tarball/<sha>`), which
    unpacks to its single top directory; Azure DevOps the zip export of its
    `items` endpoint, which unpacks to `dest` itself. Both pass one guard: a
    member that resolves outside `dest` fails the whole extraction before
    anything is written, links are never unpacked, and an archive declaring
    more than MAX_TREE_BYTES is refused."""
    import shutil
    import tempfile
    with _using(env):
        shape = _shape(slug)
        if shape is None:
            return _say(why, "`%s` is not owner/repo or org/project/repo" % (slug,))
        if not (isinstance(sha, str) and _SHA.match(sha)):
            return _say(why, "`%s` is not a commit" % (sha,))
        if not (isinstance(dest, str) and os.path.isdir(dest)):
            return _say(why, "the scratch directory `%s` is not there" % (dest,))
        cwd = cwd or os.getcwd()
        # The archive lives outside the tree it unpacks into.
        scratch = tempfile.mkdtemp(prefix="daw-archive-")
        try:
            archive = os.path.join(scratch, "export")
            if shape == 2:
                kind = _gh_tarball(slug, sha, archive, cwd, why)
            else:
                kind = _az_zip(slug, sha, archive, cwd, why)
            if kind is NO_VERDICT:
                return NO_VERDICT
            if os.path.getsize(archive) > MAX_TREE_BYTES:
                return _say(why, "the archive is larger than %d bytes" % MAX_TREE_BYTES)
            return _unpack(kind, archive, dest, why)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


def open_prs_by_me(root, limit=30, timeout=5, env=None):
    """`(prs, None)`, each PR carrying `number`, `title`, `headRefName` and
    `reviewDecision`, or `(None, why)` when the forge could not be asked."""
    why = []
    with _using(env):
        target = _target(root, why)
        if target is None:
            return None, why[0]
        provider, remote = target
        if provider == "azure":
            return _az_mine(root, remote, limit, timeout)
        return _gh_mine(root, limit, timeout)


# ── issues and work items (#106) ─────────────────────────────────────────────
#
# `daw new` under `tickets.id-source: issue` opens the ticket's issue (GitHub)
# or work item (Azure Boards) and takes its number as the ID's. Two answers,
# as `open_prs_by_me` gives: `({"number", "url"}, None)`, or `(None, why)`
# naming the CLI and the way it failed. A failure is never read as a number.
# These are the only calls in this module that write to a forge.

AZ_WORK_ITEM_TYPE = "Task"      # the one type in all four default processes
_GH_ISSUE_URL = re.compile(r"^https?://\S+/issues/([0-9]+)$")
# The same URL by its host, owner and repository: what a question about the
# issue is asked with. None of them can be an option, a `..` or a template of
# gh's (`{owner}`).
_GH_ISSUE_AT = re.compile(r"^https?://([A-Za-z0-9][A-Za-z0-9.-]*)/([A-Za-z0-9][A-Za-z0-9_-]*)/"
                          r"([A-Za-z0-9._-]*[A-Za-z0-9_-][A-Za-z0-9._-]*)/issues/[0-9]+$")


def _gh_call(argv, root, timeout):
    """`(stdout, None)`, or `(None, why)` naming the question and the way it failed."""
    got = _asked(argv, root, timeout)
    return (got.out, None) if got.asked else (None, "gh: %s" % got.failure)


def _number_ok(number):
    return isinstance(number, str) and number.isascii() and number.isdigit() \
        and int(number) > 0


def _az_item(out, remote):
    """`{"number", "url"}` of a work item az answered with, or None."""
    try:
        item = json.loads(out or "")
    except ValueError:
        return None
    if not isinstance(item, dict) or not isinstance(item.get("id"), int) or item["id"] <= 0:
        return None
    links = item.get("_links") if isinstance(item.get("_links"), dict) else {}
    html = links.get("html") if isinstance(links.get("html"), dict) else {}
    url = html.get("href")
    if not (isinstance(url, str) and re.match(r"^https?://\S+$", url)):
        url = "https://dev.azure.com/%s/%s/_workitems/edit/%d" % (
            remote["org"], remote["project"], item["id"])
    return {"number": item["id"], "url": url}


def _az_remote(root):
    why = []
    target = _target(root, why)
    if target is None:
        return None, why[0]
    provider, remote = target
    if provider != "azure":
        return None, None
    if not remote or remote.get("provider") != "azure":
        return None, ("`forge: azure` is set in .daw/config.yml and the origin remote names no "
                      "Azure DevOps repository.")
    if not _az_safe(remote["org"], remote["project"]):
        return None, "the origin remote names an Azure DevOps repository az is not given."
    return remote, None


def create_issue(root, title, body, timeout=TIMEOUT, env=None):
    """Open an issue (gh) or a work item (az, a Task) titled `title`:
    `({"number", "url"}, None)` or `(None, why)`."""
    with _using(env):
        if not (isinstance(title, str) and title.strip() and not title.startswith("-")
                and "\n" not in title):
            return None, "the title cannot be handed to the forge's CLI"
        if not (isinstance(body, str) and body and not body.startswith("-")):
            return None, "the body cannot be handed to the forge's CLI"
        remote, why = _az_remote(root)
        if why:
            return None, why
        if remote is not None:
            out, why = _az_call(["az", "boards", "work-item", "create", "--title", title,
                                 "--type", AZ_WORK_ITEM_TYPE, "--description", body,
                                 "--org", _az_org(remote), "--project", remote["project"],
                                 "--detect", "false", "-o", "json"], root, timeout)
            if why:
                return None, why
            item = _az_item(out, remote)
            if item is None:
                return None, "az answered with something that is not a work item."
            return item, None
        out, why = _gh_call(["gh", "issue", "create", "--title", title, "--body", body],
                            root, timeout)
        if why:
            return None, why
        lines = [l.strip() for l in (out or "").splitlines() if l.strip()]
        m = _GH_ISSUE_URL.match(lines[-1]) if lines else None
        if not m:
            return None, "gh answered with something that is not an issue's URL."
        return {"number": int(m.group(1)), "url": lines[-1]}, None


def _gh_issue_type(root, number, url, timeout):
    """The name of the type of issue `number`, None when it has none, as
    `(name, None)`, or `(None, why)`. Asked of the API and not of `gh issue
    view --json issueType`: a gh with no such field refuses the whole question."""
    at = _GH_ISSUE_AT.match(url)
    if not at:
        return None, "gh answered with a URL that names no repository for issue %s." % number
    out, why = _gh_call(["gh", "api", "--hostname", at.group(1),
                         "repos/%s/%s/issues/%s" % (at.group(2), at.group(3), number)],
                        root, timeout)
    if why:
        return None, why
    try:
        issue = json.loads(out or "")
    except ValueError:
        issue = None
    if isinstance(issue, dict) and str(issue.get("number")) == number:
        kind = issue.get("type")
        if kind is None:                     # null, or an organisation with no types
            return None, None
        if isinstance(kind, dict) and isinstance(kind.get("name"), str) and kind["name"].strip():
            return kind["name"].strip(), None
    return None, "gh answered with something that is not the type of issue %s." % number


def issue_view(root, number, timeout=TIMEOUT, env=None):
    """Issue or work item `number`, as `({"number", "url", "type", "given"},
    None)`, or `(None, why)` when the forge cannot say it is there. `type` is the
    forge's own name for its type, or None when it has none. `given` is the type
    `create_issue` opens every item with on that forge, or None: an item of it
    says nothing of what the work is."""
    with _using(env):
        number = str(number)
        if not _number_ok(number):
            return None, "%r is not an issue's number" % number
        remote, why = _az_remote(root)
        if why:
            return None, why
        if remote is not None:
            out, why = _az_call(["az", "boards", "work-item", "show", "--id", number,
                                 "--org", _az_org(remote), "--detect", "false", "-o", "json"],
                                root, timeout)
            if why:
                return None, why
            item = _az_item(out, remote)
            if item is None or str(item["number"]) != number:
                return None, "az answered with something that is not work item %s." % number
            fields = json.loads(out).get("fields")
            kind = fields.get("System.WorkItemType") if isinstance(fields, dict) else None
            if not (isinstance(kind, str) and kind.strip()):
                return None, "az answered with no type for work item %s." % number
            return dict(item, type=kind.strip(), given=AZ_WORK_ITEM_TYPE), None
        out, why = _gh_call(["gh", "issue", "view", number, "--json", "number,url"], root, timeout)
        if why:
            return None, why
        try:
            issue = json.loads(out or "")
        except ValueError:
            issue = None
        if not isinstance(issue, dict) or str(issue.get("number")) != number \
                or not isinstance(issue.get("url"), str) \
                or not re.match(r"^https?://\S+$", issue["url"]):
            return None, "gh answered with something that is not issue %s." % number
        kind, why = _gh_issue_type(root, number, issue["url"], timeout)
        if why:
            return None, why
        return {"number": int(number), "url": issue["url"], "type": kind, "given": None}, None


# ── what blocks an issue, as the forge's own relation (#154) ─────────────────
#
# "Blocked by" on GitHub, predecessor on Azure DevOps. Two answers, as
# `issue_view` gives: `([issue], None)`, or `(None, why)`. An answer that is
# not the whole relation (another shape, a full page) is a reason, never a
# shorter list: "no blockers" lets a ticket start. Read only: DAW never writes
# a relation, and `link_commands` names the command a person runs.

# The page GitHub is asked for; a full one may have more behind it.
RELATION_PAGE = 100
_AZ_PREDECESSOR = "System.LinkTypes.Dependency-Reverse"
_AZ_ITEM_URL = re.compile(r"^https?://\S+/_apis/wit/workItems/([0-9]+)$", re.I)
_GH_ISSUE = re.compile(r"^https?://([A-Za-z0-9.-]+)/([^/\s]+)/([^/\s]+)/issues/[0-9]+$")
# An Azure DevOps process may name its states as it likes: these are the ones
# that say the work is done, or will not be; any other one is still open.
_AZ_CLOSED = ("closed", "done")
_AZ_REMOVED = "removed"


def _gh_blocker(raw, own):
    """One issue of GitHub's answer, normalized, or None for another shape."""
    if not isinstance(raw, dict) or not isinstance(raw.get("number"), int) \
            or not isinstance(raw.get("id"), int) or raw["number"] <= 0 or raw["id"] <= 0 \
            or raw.get("state") not in ("open", "closed") \
            or not isinstance(raw.get("html_url"), str) \
            or not re.match(r"^https?://\S+$", raw["html_url"]):
        return None
    dropped = raw["state"] == "closed" and raw.get("state_reason") == "not_planned"
    return {"number": raw["number"], "id": raw["id"], "url": raw["html_url"],
            "state": "dropped" if dropped else raw["state"], "said": raw["state"],
            # Issue numbers are per repository: another one's #5 is not this one's.
            "elsewhere": raw["html_url"].rsplit("/", 1)[0].lower() != own.rsplit("/", 1)[0].lower()}


def _gh_blockers(root, number, own, timeout):
    out, why = _gh_call(["gh", "api", "repos/{owner}/{repo}/issues/%s/dependencies/blocked_by"
                         "?per_page=%d" % (number, RELATION_PAGE)], root, timeout)
    if why:
        return None, why
    try:
        got = json.loads(out or "")
    except ValueError:
        got = None
    issues = [_gh_blocker(raw, own) for raw in got] if isinstance(got, list) else [None]
    if any(i is None for i in issues):
        return None, "gh answered with something that is not what blocks issue %s." % number
    if len(issues) >= RELATION_PAGE:
        return None, ("gh answered with a full page of what blocks issue %s: there may be more."
                      % number)
    return issues, None


def _az_related(root, remote, number, timeout, seen):
    """Work item `number` with its predecessors, `({..., "before": [n]}, None)`
    or `(None, why)`. `seen` keeps each answer: a work item is asked once."""
    if number not in seen:
        out, why = _az_call(["az", "boards", "work-item", "show", "--id", number, "--expand",
                             "relations", "--org", _az_org(remote), "--detect", "false",
                             "-o", "json"], root, timeout)
        seen[number] = (None, why) if why else _az_relations(out, remote, number)
    return seen[number]


def _az_relations(out, remote, number):
    item, before = _az_item(out, remote), []
    raw = json.loads(out) if item else {}
    fields = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
    state, links = fields.get("System.State"), raw.get("relations")
    ok = bool(item) and str(item["number"]) == number and isinstance(state, str) and state \
        and (links is None or isinstance(links, list))
    for link in (links or []) if ok else []:
        if not isinstance(link, dict) or link.get("rel") != _AZ_PREDECESSOR:
            ok = ok and isinstance(link, dict)
            continue
        m = _AZ_ITEM_URL.match(str(link.get("url") or ""))
        ok = ok and bool(m)
        before.append(m.group(1) if m else "")
    if not ok:
        return None, "az answered with something that is not work item %s." % number
    low = state.strip().lower()
    return dict(item, id=item["number"], said=state, before=before, elsewhere=False,
                state="closed" if low in _AZ_CLOSED else
                "dropped" if low == _AZ_REMOVED else "open"), None


def issue_blockers(root, number, own, timeout=TIMEOUT, env=None, seen=None):
    """The issues or work items that block `number`, as `([{"number", "id",
    "url", "state": open|closed|dropped, "said", "elsewhere"}], None)`, or
    `(None, why)` when the forge cannot say. `own` is the asked issue's URL:
    a GitHub issue under another one is `elsewhere` (a work item's number is
    the organisation's, so it never is). `said` is the state as the forge
    names it. `seen`, a dict, keeps what az answered between calls."""
    with _using(env):
        number = str(number)
        if not _number_ok(number):
            return None, "%r is not an issue's number" % number
        remote, why = _az_remote(root)
        if why:
            return None, why
        if remote is None:
            return _gh_blockers(root, number, own or "", timeout)
        seen = {} if seen is None else seen
        asked, why = _az_related(root, remote, number, timeout, seen)
        if why:
            return None, why
        issues = []
        for before in asked["before"]:
            one, why = _az_related(root, remote, before, timeout, seen)
            if why:
                return None, why
            issues.append(one)
        return issues, None


def link_commands(root, number, by, own, by_id=None):
    """`(add, remove)`: the commands a person runs to write that issue `number`
    is blocked by `by`, and to take that out. Built from numbers and the
    repository `own` (the issue's URL) names, checked, and never run here."""
    import shlex
    remote, _ = _az_remote(root)
    if remote is not None:
        ends = "--id %s --relation-type predecessor --target-id %s --org %s" % (
            number, by, shlex.quote(_az_org(remote)))
        return ("az boards work-item relation add " + ends,
                "az boards work-item relation remove " + ends)
    m = _GH_ISSUE.match(own or "")
    known = m and _gh_slug_ok("%s/%s" % m.group(2, 3))
    host = " --hostname %s" % m.group(1) if known and m.group(1).lower() != "github.com" else ""
    base = "repos/%s/%s/issues" % m.group(2, 3) if known else "'repos/{owner}/{repo}/issues'"
    asked = '"$(gh api%s %s/%s --jq .id)"' % (host, base, by)
    path = "%s/%s/dependencies/blocked_by" % (base, number)
    return ("gh api%s -X POST %s -F issue_id=%s" % (host, path, asked),
            "gh api%s -X DELETE %s/%s" % (host, path, by_id or asked))
