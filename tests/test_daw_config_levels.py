"""The config's three levels: organization, repository and user (#98).

One reader, `daw/scripts/daw_config.py`, now reads nested files (version 2),
refuses a schema key that does not say who may change it, and resolves the
levels so that a lower one may only move a value the way the organization
allows. Every refusal here has its fault in `scripts/mutate.py`.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "config", "levels.schema.json")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


daw_config = _load("daw_config_levels", "daw/scripts/daw_config.py")


def schema():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """A HOME of its own, so a real ~/.daw/config.yml never takes part."""
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    return h


@pytest.fixture()
def repo(tmp_path, home):
    r = tmp_path / "proj"
    (r / ".daw").mkdir(parents=True)
    return r


def write(base, text):
    (base / ".daw").mkdir(parents=True, exist_ok=True)
    path = base / ".daw" / "config.yml"
    path.write_text(text)
    return str(path)


# ── C1: a version 1 file means what it meant ──────────────────────────────────

def test_a_version_1_file_resolves_as_today(repo):
    write(repo, "version: 1\nspec-format: openspec\n")
    levels = daw_config.levels_for(str(repo))
    assert [lv for lv, _, _ in levels] == ["organization"]
    effective, origin = daw_config.resolve(levels)
    assert effective["spec-format"] == "openspec"
    assert origin["spec-format"] == "organization"
    assert daw_config.spec_format(str(repo)) == "openspec"
    assert daw_config.load(str(repo)) == {"version": 1, "spec-format": "openspec"}


def test_a_missing_value_comes_from_the_schema_default(repo):
    write(repo, "version: 1\n")
    effective, origin = daw_config.resolve(daw_config.levels_for(str(repo)))
    assert effective["spec-format"] == "daw" and origin["spec-format"] == "default"


def test_no_file_at_any_level_is_still_none(repo):
    assert daw_config.levels_for(str(repo)) == []
    assert daw_config.load(str(repo)) is None
    assert daw_config.spec_format(str(repo)) == "daw"


def test_the_bundled_schema_declares_both_keywords(repo):
    props = daw_config.load_schema()["properties"]
    assert props["version"]["enum"] == [1, 2]
    assert props["spec-format"]["x-daw-levels"] == ["organization"]
    assert props["spec-format"]["x-daw-merge"] == "fixed"
