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
FULL_ACCESS_KEY = "run.full-access"
ISOLATED = "DAW_ISOLATED"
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


def full_access_allowed(repo, env=None):
    """`(True, None)` when a run in `repo` may start: `run.full-access` is
    false, or it is true and `DAW_ISOLATED` is exactly `1` in `env` (the
    process's environment by default), the operator's statement that the run
    is inside a container or a virtual machine. `(False, sentence)` naming the
    variable otherwise, and when the settings cannot be read. `daw run` (#112)
    asks this before it starts the tool."""
    try:
        import daw_config
        data = daw_config.load(repo)
    except Exception as why:                                  # noqa: BLE001
        return False, ("the settings cannot be read, so `%s` cannot be: %s"
                       % (FULL_ACCESS_KEY, why))
    if ((data or {}).get("run") or {}).get("full-access") is not True:
        return True, None
    env = os.environ if env is None else env
    if env.get(ISOLATED) == "1":
        return True, None
    return False, ("`%s` is true and %s=1 is not set: the tool's widest permission mode runs "
                   "only inside a container or a virtual machine, and %s=1 in the run's "
                   "environment is the operator's statement that it does (docs/worker.md)"
                   % (FULL_ACCESS_KEY, ISOLATED, ISOLATED))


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


REDACTED = "[redacted: %s]"


def _secrets(env):
    """`[(value, variable)]` of every worker credential that holds a value,
    longest first, so a token that contains another is replaced whole."""
    env = os.environ if env is None else env
    found = [(env.get(var), var) for var, _ in CREDENTIALS]
    return sorted([(v, var) for v, var in found if isinstance(v, str) and v],
                  key=lambda pair: -len(pair[0]))


def redact(text, env=None):
    """`(text, replaced)`: `text` with every value of `DAW_GITHUB_TOKEN` and
    `DAW_AZURE_TOKEN` (in `env`, the process's environment by default)
    replaced by `[redacted: <variable>]`, as written and as JSON escapes it,
    and whether anything was. With neither variable set, `text` unchanged and
    False. Every text DAW writes from a run goes through it; #109 parks the
    ticket on `replaced`."""
    if not isinstance(text, str):
        return text, False
    replaced = False
    for value, var in _secrets(env):
        forms = {value, json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
        for form in sorted(forms, key=len, reverse=True):
            if form in text:
                text = text.replace(form, REDACTED % var)
                replaced = True
    return text, replaced


def redact_bytes(data, env=None):
    """`redact` for a file's bytes: as UTF-8 text when they are, else each
    credential's bytes replaced as they are."""
    try:
        text = data.decode("utf-8")
    except (AttributeError, UnicodeDecodeError):
        if not isinstance(data, bytes):
            return data, False
        replaced = False
        for value, var in _secrets(env):
            raw = value.encode("utf-8")
            if raw in data:
                data = data.replace(raw, (REDACTED % var).encode("utf-8"))
                replaced = True
        return data, replaced
    text, replaced = redact(text, env)
    return (text.encode("utf-8") if replaced else data), replaced


def scrub(text):
    """`text` redacted, for a writer that only needs the text."""
    return redact(text)[0]


def _now():
    try:
        import daw_receipt
        return daw_receipt.now_iso()
    except Exception:                                         # noqa: BLE001
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def journal_line(record):
    """The text of one journal line for `record`, redacted, as every journal
    writer writes it."""
    return scrub(json.dumps(record, sort_keys=True))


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
