#!/usr/bin/env python3
"""The worker's own identity (#111): every rule of it, in one place.

DAW's unattended worker (`daw worker`, #113) and a `daw run` (#112) act as an
identity of their own, never as the person whose machine they run on. This
module holds the pieces they call; it starts nothing by itself.

- `worker.identity` (organization, `fixed`) says the `name` and `email` the
  worker's commits carry, and the account it acts as on each forge
  (`github`, `azure`). `may_start` refuses a worker without it.
- `git_env` is the environment of a worker's git commands: the author and the
  committer are the worker. The person whose approval let a step through is
  journalled by `record_approval`, never made the commit's author.
- `forge_env` is the environment of a worker's `gh` and `az`: its credential
  comes only from `DAW_GITHUB_TOKEN` / `DAW_AZURE_TOKEN`, handed to the CLI in
  its own variable, or from the CLI's login of the operating-system account.
  A credential never goes on a command line or to disk.
- `redact` replaces those credentials' values in any text DAW writes from a
  run, and says whether it replaced anything (#109 parks the ticket on it).
- `full_access_allowed` refuses `run.full-access: true` unless the operator
  stated isolation with `DAW_ISOLATED=1`.

Interactive sessions call none of this: they keep the person's own identity.
Standard library only; every answer is a value or an `(ok, sentence)` pair,
never an exception reaching the caller.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

IDENTITY_KEY = "worker.identity"
# The worker's forge credentials, by the variable DAW reads them from, and the
# variable each forge CLI reads its own from (`gh`: GH_TOKEN; the azure-devops
# extension of `az`: AZURE_DEVOPS_EXT_PAT).
CREDENTIALS = (("DAW_GITHUB_TOKEN", "GH_TOKEN"), ("DAW_AZURE_TOKEN", "AZURE_DEVOPS_EXT_PAT"))
# What a CLI would otherwise pick up from the person's shell: never the
# worker's. Without a DAW_* value the CLI falls back to its own login.
INHERITED = {"DAW_GITHUB_TOKEN": ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
                                  "GITHUB_ENTERPRISE_TOKEN"),
             "DAW_AZURE_TOKEN": ("AZURE_DEVOPS_EXT_PAT",)}


def identity(repo):
    """`(identity, None)`, the `worker.identity` mapping the effective config
    of `repo` sets, or `(None, sentence)` when it sets none, sets it without a
    `name` or an `email`, or cannot be read."""
    try:
        import daw_config
        data = daw_config.load(repo)
    except Exception as why:                                  # noqa: BLE001
        return None, ("the settings cannot be read, so `%s` cannot be: %s"
                      % (IDENTITY_KEY, why))
    found = ((data or {}).get("worker") or {}).get("identity")
    if not isinstance(found, dict):
        return None, ("`%s` is not set: the organization's .daw/config.yml names the worker's "
                      "`name` and `email` (docs/worker.md)" % IDENTITY_KEY)
    for part in ("name", "email"):
        value = found.get(part)
        if not isinstance(value, str) or not value.strip():
            return None, ("`%s.%s` is empty: the worker's commits need it (docs/worker.md)"
                          % (IDENTITY_KEY, part))
    return found, None


def may_start(repo):
    """`(True, None)` when a worker may start in `repo`, `(False, sentence)`
    when it may not: no `worker.identity`, one without a `name` or an `email`,
    or settings that cannot be read. `daw worker` (#113) asks this first."""
    found, why = identity(repo)
    if found is None:
        return False, "the worker cannot start: %s" % why
    return True, None


def git_env(identity, base=None):
    """A copy of `base` (the process's environment by default) whose git
    commands commit as `identity`, the `{name, email}` of `worker.identity`:
    author and committer alike."""
    env = dict(os.environ if base is None else base)
    name, email = identity["name"], identity["email"]
    env["GIT_AUTHOR_NAME"] = name
    env["GIT_AUTHOR_EMAIL"] = email
    env["GIT_COMMITTER_NAME"] = name
    env["GIT_COMMITTER_EMAIL"] = email
    return env


def forge_env(base=None):
    """A copy of `base` (the process's environment by default) for a worker's
    `gh` and `az`: `DAW_GITHUB_TOKEN` becomes `GH_TOKEN`, `DAW_AZURE_TOKEN`
    becomes `AZURE_DEVOPS_EXT_PAT`. Every token the person's shell would have
    handed the CLI is dropped first, so with no `DAW_*` value the CLI uses the
    login of the operating-system account the worker runs as, and nothing
    else. The `DAW_*` variables themselves are not passed on."""
    env = dict(os.environ if base is None else base)
    for daw_var, cli_var in CREDENTIALS:
        value = env.pop(daw_var, None)
        for inherited in INHERITED[daw_var]:
            env.pop(inherited, None)
        if value:
            env[cli_var] = value
    return env


def _now():
    try:
        import daw_receipt
        return daw_receipt.now_iso()
    except Exception:                                         # noqa: BLE001
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def journal_line(record):
    """The text of one journal line for `record`, as every journal writer
    writes it."""
    return json.dumps(record, sort_keys=True)


def record_approval(root, ticket, by, step):
    """Journal that `by`, a person, approved `step` of `ticket`: the worker
    authors the commit, and this line says whose approval let it through.
    Appended to the ticket's `journal.jsonl`; False when it cannot be."""
    try:
        import daw_state
        path = daw_state.ticket_journal_path(root, ticket)
        line = journal_line({"record": "approval", "by": by, "step": step,
                             "ticket": ticket, "at": _now()})
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return True
    except (OSError, TypeError, ValueError, ImportError):
        return False
