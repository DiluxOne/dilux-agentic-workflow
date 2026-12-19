"""#110: headless profiles per adapter, how a run starts a tool, and what it may not do.

Every adapter's `adapter.json` carries a `headless` profile: how the tool
starts without a person, where the prompt goes, its permission arguments and
whether DAW's hooks load when it runs that way. `daw/scripts/headless.py`
starts a tool from that profile, in its own process group, with a timeout, and
scoped to one ticket and one phase by `DAW_RUN_TICKET` / `DAW_RUN_PHASE`, which
every hook then holds the run to. A runner's prompt is not a person's turn.

Every test runs a fake tool binary (`tests/fixtures/fake_tool.py`) and no
model: nothing here reaches a network or a paid service.
"""
import glob
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
FIELDS = ("argv", "prompt", "prompt_args", "permission_args", "full_access_args",
          "model_arg", "hooks_headless", "hooks_needs", "source")
# Each tool's "skip all permissions" spelling: never in `permission_args`.
SKIP_ALL = {"--dangerously-skip-permissions", "bypassPermissions", "--allow-all",
            "--allow-all-tools", "--yolo", "--force", "--auto",
            "--dangerously-bypass-approvals-and-sandbox"}
ADAPTERS = sorted(os.path.basename(os.path.dirname(p))
                  for p in glob.glob(os.path.join(ROOT, "adapters", "*", "adapter.json")))

sys.path.insert(0, SCRIPTS)


def profile_of(tool):
    with open(os.path.join(ROOT, "adapters", tool, "adapter.json"), encoding="utf-8") as fh:
        return json.load(fh).get("headless")


# ── C1: every adapter has a headless profile with every field ────────────────

def test_c1_the_six_adapters_are_all_here():
    assert ADAPTERS == ["claude", "codex", "copilot", "cursor", "gemini", "opencode"]


@pytest.mark.parametrize("tool", ADAPTERS)
def test_c1_every_adapter_has_a_headless_profile_with_every_field(tool):
    prof = profile_of(tool)
    assert isinstance(prof, dict), "%s: adapter.json has no `headless` profile" % tool
    missing = [f for f in FIELDS if f not in prof]
    assert not missing, "%s: the headless profile lacks %s" % (tool, ", ".join(missing))
    assert prof["argv"] and all(isinstance(a, str) and a for a in prof["argv"]), tool
    assert prof["prompt"] in ("stdin", "arg"), tool
    for key in ("prompt_args", "permission_args", "full_access_args", "model_arg"):
        assert isinstance(prof[key], list) and all(isinstance(a, str) for a in prof[key]), \
            "%s: `%s` is a list of strings" % (tool, key)
    if prof["prompt"] == "arg":
        assert "{prompt}" in prof["prompt_args"], "%s: the prompt has nowhere to go" % tool
    else:
        assert "{prompt}" not in prof["prompt_args"], "%s: stdin, yet a {prompt} argument" % tool
    assert "{model}" in prof["model_arg"], tool
    assert prof["hooks_headless"] in (True, False, "unverified"), tool
    assert isinstance(prof["hooks_needs"], str) and prof["hooks_needs"].strip(), tool
    assert re.match(r"^https://[^\s/]+\.[^\s/]+/\S*$", prof["source"]), \
        "%s: `source` is the documentation URL that says how it runs headless" % tool
    # The permission arguments are never the tool's "skip all permissions":
    # that one lives in `full_access_args`, added only under `run.full-access`.
    assert prof["full_access_args"], "%s: say what the full-access flag is" % tool
    widest = [a for a in prof["permission_args"] if a in SKIP_ALL]
    assert not widest, "%s: %s is the full-access flag, never a default" % (tool, widest)


def test_c1_hooks_under_headless_are_what_the_documentation_says():
    got = {tool: profile_of(tool)["hooks_headless"] for tool in ADAPTERS}
    assert got == {"claude": True, "opencode": True, "copilot": True,
                   "codex": False, "gemini": False, "cursor": "unverified"}, got
