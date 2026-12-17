"""The suite must not depend on the user's global git config.

Four tests build a bare remote and then read it back with `git -C <bare> …`.
Where `safe.bareRepository=explicit` is set globally (a hardened developer
machine, the autopilot's runner), git refuses to find that bare repository
implicitly, and the tests failed while the scripts they measure were fine.
Each of those reads scopes `-c safe.bareRepository=all` to its own command.

This file runs the four in a child pytest whose global config is a temporary
file, so the result is the same on every machine: with the key set (C1) and
without it (C2) they pass. Remove the scoping from any of them and the run
under `explicit` goes red, which is what the mutations in scripts/mutate.py
inject (C3).
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FOUR = [
    "tests/test_family_catalog.py::test_bootstrap_write_publica_la_semilla_sin_el_workspace",
    "tests/test_family_index_pr.py::test_publish_se_niega_en_main_y_publica_en_rama",
    "tests/test_family_index_pr.py::test_update_row_de_punta_a_punta_edita_una_fila_y_abre_su_pr",
    "tests/test_validators.py::test_flow_current_con_remoto_ofrece_push_y_pushea",
]

NEUTRAL = (
    "[user]\n\temail = daw-test@example.invalid\n\tname = DAW test\n"
    "[commit]\n\tgpgsign = false\n"
    "[init]\n\tdefaultBranch = main\n"
)
EXPLICIT = "[safe]\n\tbareRepository = explicit\n"


def _run_four(tmp_path, extra_config, root=ROOT):
    cfg = tmp_path / "gitconfig"
    cfg.write_text(NEUTRAL + extra_config, encoding="utf-8")
    env = dict(os.environ)
    # Nothing of the machine's own git config may decide the result.
    for k in list(env):
        if k.startswith("GIT_"):
            del env[k]
    env["GIT_CONFIG_GLOBAL"] = str(cfg)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--basetemp", str(tmp_path / "child"), *FOUR],
        cwd=root, env=env, capture_output=True, text=True)
    out = r.stdout + r.stderr
    return r.returncode, out


def _summary(out):
    counts = dict((k, int(n)) for n, k in re.findall(r"(\d+) (passed|failed|error|errors)", out))
    return counts


def test_los_cuatro_pasan_con_safe_bare_repository_explicit(tmp_path):
    code, out = _run_four(tmp_path, EXPLICIT)
    counts = _summary(out)
    assert code == 0 and counts.get("passed") == 4 \
        and not counts.get("failed") and not counts.get("error") and not counts.get("errors"), \
        "the tests that read a bare remote depend on the global git config:\n" + out[-2000:]



def test_los_cuatro_pasan_sin_la_clave(tmp_path):
    code, out = _run_four(tmp_path, "")
    counts = _summary(out)
    assert code == 0 and counts.get("passed") == 4 \
        and not counts.get("failed") and not counts.get("error") and not counts.get("errors"), \
        "the four tests stopped passing with a plain global config:\n" + out[-2000:]


SCOPE = '"-c", "safe.bareRepository=all", '


def _scoping_mutations():
    spec = importlib.util.spec_from_file_location(
        "daw_mutate", os.path.join(ROOT, "scripts", "mutate.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    found = []
    for label, fault in mod.MUTATIONS:
        probe = getattr(fault, "probe", None)
        if probe and probe[0] == "text" and SCOPE in probe[2] and SCOPE not in probe[3]:
            found.append((label, fault, probe[1]))
    return found


def test_quitar_el_alcance_lo_caza_la_suite_y_su_mutacion(tmp_path):
    muts = _scoping_mutations()
    # One mutation per scoped read: removing it from any single test is a fault
    # of its own, never hidden behind another.
    files = sorted(rel for _, _, rel in muts)
    assert files == ["tests/test_family_catalog.py", "tests/test_family_index_pr.py",
                     "tests/test_family_index_pr.py", "tests/test_validators.py"], \
        "scripts/mutate.py must remove each of the four scopings, one mutation each: " + repr(files)
    copy = tmp_path / "daw"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(
        ".git", "__pycache__", ".pytest_cache", ".dx-central", ".dx-io"))
    for label, fault, _ in muts:
        problem = fault(str(copy))
        assert problem is None, label + ": " + problem
    code, out = _run_four(tmp_path, EXPLICIT, root=str(copy))
    counts = _summary(out)
    assert code != 0 and counts.get("failed") == 4 and not counts.get("passed"), \
        "with the scoping removed the suite check under explicit stayed green:\n" + out[-2000:]
