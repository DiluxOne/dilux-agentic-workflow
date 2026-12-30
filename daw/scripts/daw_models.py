#!/usr/bin/env python3
"""Which model a role runs on now (#115).

One question for its two callers, the subagent hook (`hook-gate.py --mode
subagent`) and `daw run` (`daw_run.py`): which size and which model does this
role get? Neither of them holds a rule about roles or sizes.

- **Roles** are the fixed tables below: DAW's agents, and the phases for a
  headless run's own session. A subagent that is not DAW's has no role, and
  DAW leaves its call and its record alone.
- **Sizes** come from `models.roles` of the config a ticket uses
  (`daw_config.load`: its recorded one, past CLASSIFY).
- **Models** come from `models.sizes.<adapter>` in the live `~/.daw/config.yml`
  of whoever runs, never from the ticket's record: that one is committed and
  may hold another person's mapping, and a model's name must not reach a
  command line from a file of the repository.
- **What a tool can do** is the `models` block of its `adapter.json`: how a
  subagent's model is passed and which values it takes, or `subagent: false`.
- **The ladder** is `escalate`, in CODE: after `after` failed review rounds of
  the block in progress the next attempt gets the next larger size, up to the
  last. The rounds are the ones `limits.review-rounds` counts
  (`daw_park.failures`), so the two never disagree and an unpark of
  `review-limit` starts both again.

The answer is `{role, size, model, why, block, attempt, ...}`, with `model:
inherit` and `why` whenever DAW chooses none, and it never raises: a model
nobody could choose leaves the call, or the run, as it was. `why` names the
key to look at and never what else a config file holds.

Standard library only, like every script the hooks run.
"""
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

INHERIT = "inherit"
PLUGIN = "daw:"
VERIFIER = "daw-module-verifier"
AGENTS = {"daw-implementer": "implement", "daw-arch-auditor": "audit",
          "daw-sec-auditor": "audit", "daw-impact-scanner": "audit"}
PHASES = {"DEFINE": "define", "PLAN": "plan", "VERIFY": "verify"}
SIZES = ("small", "medium", "large")
AFTER_DEFAULT = 2
# How a hook hands a subagent its model. A recipe that names another way is a
# tool this version cannot choose for.
UPDATED_INPUT = "updatedInput"
# A model's name, as an argument of a command may hold it: `haiku`,
# `openai/gpt-5`, `claude-opus-5-5[1m]`, and never an option (`-x`).
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,127}")


def name_ok(value):
    """Is `value` a model's name, safe as one argument of a command?"""
    return isinstance(value, str) and bool(_NAME.fullmatch(value))


# ── Roles ────────────────────────────────────────────────────────────────────

def role_of_agent(name, phase):
    """The role of the subagent `name`, or None when it is not DAW's."""
    if not isinstance(name, str):
        return None
    name = name.strip()
    if name.startswith(PLUGIN):
        name = name[len(PLUGIN):]
    if name == VERIFIER:
        return "review" if phase == "CODE" else "verify"
    return AGENTS.get(name)


# ── What the tool can do ─────────────────────────────────────────────────────

def _recipe(tool):
    """`(label, how)`: the tool's name, and how its adapter passes a
    subagent's model (`{via, field, values}`), None when it cannot."""
    import headless
    recipe = headless.load_recipe(tool) or {}
    models = recipe.get("models")
    how = models.get("subagent") if isinstance(models, dict) else None
    ok = (isinstance(how, dict) and how.get("via") == UPDATED_INPUT
          and isinstance(how.get("field"), str) and isinstance(how.get("values"), list))
    return recipe.get("label") or str(tool), how if ok else None


def cannot_choose(tool):
    """Why no subagent of `tool` gets a model of its own, or None when one can."""
    label, how = _recipe(tool)
    return None if how else "%s cannot choose a model per subagent" % label


# ── The choice ───────────────────────────────────────────────────────────────

def _rule(root, role):
    """`models.roles.<role>` as the config a ticket uses resolves it."""
    import daw_config
    data = daw_config.load(root) or {}
    return ((data.get("models") or {}).get("roles") or {}).get(role) or {}


def _place(root, state, block=None):
    """`(block, attempt)` of the block in progress in CODE (or of `block`, when
    several are, #118), else `(None, None)`: the attempt is one more than the
    failed review rounds of the block."""
    if not isinstance(state, dict) or state.get("phase") != "CODE" or not state.get("ticket"):
        return None, None
    import daw_park
    import daw_tests
    if block is None:
        block = daw_tests.block_in_progress(root, state)
    if block is None:
        return None, None
    return block, daw_park.failures(root, state["ticket"], "review", "block %d" % block) + 1


def _step(rule, attempt):
    """`(size, escalated_from)` of the role's `attempt` at a block (None
    outside one). Only larger sizes are steps, the smallest first: a repository
    that starts a role higher never makes an escalation go down."""
    size = rule["size"]
    larger = [s for s in SIZES[SIZES.index(size) + 1:] if s in (rule.get("escalate") or [])]
    sizes = [size] + larger
    failed = (attempt or 1) - 1
    at = min(failed // (rule.get("after") or AFTER_DEFAULT), len(larger))
    return sizes[at], (sizes[at - 1] if at else None)


def _choose(root, state, tool, role, subagent, out, block=None):
    """Fill `out`; the reason no model was chosen, or None when one was."""
    import daw_config
    label, how = _recipe(tool)
    cannot = cannot_choose(tool) if subagent else None
    out["block"], out["attempt"] = _place(root, state, block)
    try:
        rule = _rule(root, role)
    except Exception:                                         # noqa: BLE001
        return cannot or "the config cannot be read: `daw.py config show` says why"
    if rule.get("size"):
        out["size"], out["escalated_from"] = _step(rule, out["attempt"])
    if cannot:
        return cannot
    if out["size"] is None:
        return "the config sets no size for `%s`" % role
    try:
        sizes = daw_config.user_sizes(tool)
    except Exception:                                         # noqa: BLE001
        return "your ~/.daw/config.yml cannot be read: `daw.py config show` says why"
    model = sizes.get(out["size"])
    where = "`models.sizes.%s` in your ~/.daw/config.yml" % tool
    if model is None:
        return "no model for `%s` on `%s`: set %s" % (out["size"], tool, where)
    if model == INHERIT:
        return "%s maps `%s` to `%s`" % (where, out["size"], INHERIT)
    if not name_ok(model):
        return "what %s maps `%s` to is not a model name" % (where, out["size"])
    if subagent and model not in how["values"]:
        return ("a subagent on %s takes only %s, and %s maps `%s` to `%s`"
                % (label, ", ".join(how["values"]), where, out["size"], model))
    out["model"] = model
    return None


def choose(root, state, tool, role, subagent=True, block=None):
    """The model of `role` on `tool` now, as the module says: the keys that
    apply and no others. Never raises."""
    out = {"role": role, "size": None, "model": INHERIT}
    try:
        why = _choose(root, state, tool, role, subagent, out, block)
    except Exception as exc:                                  # noqa: BLE001
        out["model"] = INHERIT
        why = "the model could not be chosen (%s)" % type(exc).__name__
    if why:
        out["why"] = why
    return {k: v for k, v in out.items() if v is not None}


# ── A headless run's own session, for `daw run` ──────────────────────────────

def for_run(root, state, tool, phase):
    """The choice for the session `daw run` starts on `phase`. CODE is the
    implementer's only where the tool cannot give a subagent its own model:
    elsewhere the implementer has it, and the session that coordinates the
    blocks keeps the tool's."""
    role = PHASES.get(phase)
    why = "%s has no role of its own" % phase
    if phase == "CODE":
        why = "the session that coordinates CODE keeps the tool's model, its subagents have theirs"
        try:
            role = "implement" if cannot_choose(tool) else None
        except Exception as exc:                              # noqa: BLE001
            why = "the model could not be chosen (%s)" % type(exc).__name__
    if role is None:
        return {"model": INHERIT, "why": why}
    return choose(root, state, tool, role, subagent=False)


def for_block(root, state, tool, role, block):
    """The choice for a headless run of `role` (`implement`, `review` or
    `audit`) on `block` of the spec (#118): the block's own ladder."""
    return choose(root, state, tool, role, subagent=False, block=block)


# ── A subagent's call, for the hook ──────────────────────────────────────────

def for_subagent(root, state, tool, name):
    """The choice for the subagent `name`, or None when it is not DAW's."""
    role = role_of_agent(name, (state or {}).get("phase"))
    return None if role is None else choose(root, state, tool, role)


def start_output(tool, event, chosen):
    """What the hook prints before the call so it starts with the model
    chosen: the whole original input with only the model set, and no
    permission decision. None when the call goes on as it came."""
    given = event.get("tool_input")
    if chosen.get("model", INHERIT) == INHERIT or not isinstance(given, dict):
        return None
    how = _recipe(tool)[1]
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                   UPDATED_INPUT: dict(given, **{how["field"]: chosen["model"]})}}


def resolved(event):
    """The model the tool says a subagent ran on (`resolvedModel` of the
    call's result), or None when it names none."""
    result = event.get("tool_response")
    model = result.get("resolvedModel") if isinstance(result, dict) else None
    return model if name_ok(model) else None
