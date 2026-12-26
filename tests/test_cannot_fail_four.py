"""The four checks the ledger named without a reason (#184) can fail.

`kill_map_ledger.py` found four `bad`s of `scripts/verify_install.sh` that no
fault in `scripts/mutate.py` provoked and `docs/CHECKS-THAT-CANNOT-FAIL.md`
did not carry. Each of them can fail, so each gets a fault: this pins the
fault to its check, so that deleting the fault, or carrying the check in the
ledger without a reason, is a red test rather than a red `mutations` job on
`main` (C1, C2). It then applies each fault to a copy of the repository and
runs the check's own command against it (C3), with no forge CLI and no model
on PATH (C4).
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUITE = os.path.join(ROOT, "scripts", "verify_install.sh")
LEDGER = os.path.join(ROOT, "docs", "CHECKS-THAT-CANNOT-FAIL.md")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mutate = _load("mutate_184", "scripts/mutate.py")
ledger = _load("kill_map_ledger_184", "scripts/kill_map_ledger.py")

# Each of the four `bad` messages, as `declared_bads` reads them, and the fault
# of `MUTATIONS` that makes it fire.
PINNED = {
    "PreToolUse should block a phase jump":
        "validate-transition's own PreToolUse mode reads a Block as nothing to object to",
    "an installed repo still reads the retired spec-format: $CFOUT":
        "a retired key is read as a live one again",
    "the template still writes ACs the validator cannot match on":
        "the PRD template goes back to free-prose ACs, with no EARS `SHALL` anywhere",
    "the session boot wrote a state at IDLE, which the resolver would read as a ticket":
        "the session boot materialises an IDLE template again",
}


def _labels():
    return {label for label, _ in mutate.MUTATIONS}


def _ledger_reasons():
    return ledger.reasons_from(LEDGER)


def test_c1_each_of_the_four_is_provoked_or_carried_with_a_reason():
    with open(SUITE, encoding="utf-8") as fh:
        declared = ledger.declared_bads(fh.read())
    carried = ledger.read_ledger(LEDGER) or set()
    reasons = _ledger_reasons()
    labels = _labels()
    for bad, fault in PINNED.items():
        assert bad in declared, "verify_install.sh no longer says %r" % bad
        key = ledger._key(bad)
        if fault in labels:
            continue
        assert key in carried, \
            "%r has no fault in MUTATIONS (%r) and the ledger does not carry it" % (bad, fault)
        reason = reasons.get(key, "")
        assert reason and "Unjustified" not in reason, \
            "the ledger carries %r without a reason" % bad


# The file each check exercises: the fault pinned to it has to break that file,
# or it provokes something else and the check is still never measured.
TARGET = {
    "PreToolUse should block a phase jump": "daw/scripts/validate-transition.py",
    "an installed repo still reads the retired spec-format: $CFOUT": "daw/scripts/daw_config.py",
    "the template still writes ACs the validator cannot match on": "skills/daw-create-prd/SKILL.md",
    "the session boot wrote a state at IDLE, which the resolver would read as a ticket":
        "daw/scripts/session-boot.py",
}


def _faults():
    return dict(mutate.MUTATIONS)


def test_c2_each_of_the_four_is_pinned_to_a_named_fault_never_neither():
    faults = _faults()
    carried = ledger.read_ledger(LEDGER) or set()
    for bad, label in PINNED.items():
        key = ledger._key(bad)
        in_list = label in faults
        assert in_list or key in carried, "%r is neither provoked nor carried" % bad
        if in_list:
            # Provoked AND carried is the ledger's other red: an entry that can
            # be measured now.
            assert key not in carried, "%r has a fault and the ledger still carries it" % bad
            probe = getattr(faults[label], "probe", None)
            assert probe and probe[1] == TARGET[bad], \
                "the fault %r does not break %s, the file its check runs" % (label, TARGET[bad])
    assert len(set(PINNED.values())) == len(PINNED), "two checks pinned to one fault"


# ── C3: each fault, applied, takes its check's own command to the failing branch

_SKIP = shutil.ignore_patterns(".git", ".dx-central", ".dx-io", "__pycache__", ".pytest_cache")


def _tree(tmp_path, label=None):
    """A copy of the repository, with the fault `label` applied when given."""
    src = tmp_path / "src"
    shutil.copytree(ROOT, src, ignore=_SKIP)
    if label is not None:
        faults = _faults()
        assert label in faults, "no fault %r in MUTATIONS" % label
        problem = faults[label](str(src))
        assert problem is None, "the fault %r does not apply: %s" % (label, problem)
    return src


def _env(**extra):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
           "HOME": os.environ.get("HOME", "/tmp")}
    env.update(extra)
    return env


def _install(src, repo):
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True, env=_env())
    subprocess.run(["bash", str(src / "install.sh"), str(repo), "--target", "claude"],
                   check=True, capture_output=True, env=_env())
    return repo


def _phase_jump_allowed(src, tmp_path):
    """verify_install.sh: `PreToolUse should block a phase jump`."""
    repo = _install(src, tmp_path / "jump")
    state = repo / ".daw-state.json"
    state.write_text(json.dumps({"phase": "IDLE", "tier": None, "gates": {}, "history": []}))
    jump = {"tier": "FEATURE", "phase": "CLOSEOUT", "gates": {},
            "history": [{"timestamp": "2026-12-21T00:00:00Z", "from": "IDLE",
                         "to": "CLOSEOUT", "action": "x"}]}
    envelope = json.dumps({"tool_name": "Write", "tool_input": {
        "file_path": str(state), "content": json.dumps(jump)}})
    r = subprocess.run([sys.executable, str(repo / ".daw/scripts/validate-transition.py"),
                        "--mode", "pre", "--state", str(state),
                        "--graph", str(repo / ".daw/rules/transition-graph.json")],
                       input=envelope, capture_output=True, text=True,
                       env=_env(CLAUDE_PROJECT_DIR=str(repo)))
    # The refusal this check is about is the FSM's own Block, the branch the
    # fault breaks; a refusal for some other reason would measure nothing.
    assert "DAW FSM blocked the write to the state" in r.stderr, r.stderr
    return r.returncode == 0


def _retired_key_read(src, tmp_path):
    """verify_install.sh: `an installed repo still reads the retired spec-format`."""
    repo = _install(src, tmp_path / "config")
    home = tmp_path / "home"
    home.mkdir()
    (repo / ".daw").mkdir(exist_ok=True)
    (repo / ".daw/config.yml").write_text("version: 1\nspec-format: openspec\nforge: azure\n")
    r = subprocess.run([sys.executable, ".daw/scripts/daw_config.py", "--repo", "."],
                       cwd=str(repo), capture_output=True, text=True, env=_env(HOME=str(home)))
    assert "forge: azure" in r.stdout, "the file is no longer read at all: %r" % r.stdout
    return "spec-format" in r.stdout


def _template_without_shall(src, tmp_path):
    """verify_install.sh: `the template still writes ACs the validator cannot match on`."""
    r = subprocess.run(["grep", "-q", "SHALL", str(src / "skills/daw-create-prd/SKILL.md")],
                       env=_env())
    return r.returncode != 0


def _boot_wrote_idle_state(src, tmp_path):
    """verify_install.sh: `the session boot wrote a state at IDLE`."""
    repo = _install(src, tmp_path / "boot")
    r = subprocess.run(["bash", str(repo / ".claude/hooks/session-start.sh")], cwd=str(repo),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       env=_env(CLAUDE_PROJECT_DIR=str(repo)))
    assert "orchestrator" in r.stdout, "the session boot emitted nothing: %r" % r.stderr[-500:]
    return (repo / ".daw-state.json").exists() or \
        (repo / ".daw-sessions" / "classify.json").exists()


CHECKS = {
    "PreToolUse should block a phase jump": _phase_jump_allowed,
    "an installed repo still reads the retired spec-format: $CFOUT": _retired_key_read,
    "the template still writes ACs the validator cannot match on": _template_without_shall,
    "the session boot wrote a state at IDLE, which the resolver would read as a ticket":
        _boot_wrote_idle_state,
}


@pytest.mark.parametrize("bad", sorted(PINNED))
def test_c3_the_fault_takes_its_check_to_the_failing_branch(bad, tmp_path):
    check = CHECKS[bad]
    clean = tmp_path / "clean"
    clean.mkdir()
    assert not check(_tree(clean), clean), "%r fails on the unmutated tree" % bad
    broken = tmp_path / "broken"
    broken.mkdir()
    assert check(_tree(broken, PINNED[bad]), broken), \
        "the fault %r does not make %r fire" % (PINNED[bad], bad)


# ── C4: no network, no paid model ─────────────────────────────────────────────

_FORBIDDEN = ("gh", "az", "claude", "opencode")


def _path_without_forge_or_model(tmp_path):
    """A PATH holding every tool this machine has, except a forge CLI or a model."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            target = os.path.join(d, name)
            if name in _FORBIDDEN or (bin_dir / name).exists():
                continue
            if os.path.isfile(target) and os.access(target, os.X_OK):
                os.symlink(target, bin_dir / name)
    return str(bin_dir)


def test_c4_the_four_faults_run_with_no_network_and_no_paid_model(tmp_path, monkeypatch):
    path = _path_without_forge_or_model(tmp_path)
    for name in os.environ.copy():
        monkeypatch.delenv(name)
    monkeypatch.setenv("PATH", path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in _FORBIDDEN:
        assert shutil.which(name, path=path) is None, "%s is on the test's PATH" % name

    # Every fault, the four included, still applies where it was written.
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "mutate.py"),
                        "--check-anchors"], capture_output=True, text=True, env=_env())
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    template = PINNED["the template still writes ACs the validator cannot match on"]
    assert template in _faults(), "no fault %r in MUTATIONS" % template
    probe = _faults()[template].probe
    assert probe[0] == "regex" and probe[5] == 0, "the template's fault takes one SHALL only"

    for i, (bad, check) in enumerate(sorted(CHECKS.items())):
        where = tmp_path / ("f%d" % i)
        where.mkdir()
        assert check(_tree(where, PINNED[bad]), where), \
            "with no forge and no model, %r does not make %r fire" % (PINNED[bad], bad)
