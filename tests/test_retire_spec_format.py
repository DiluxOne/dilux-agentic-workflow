"""OpenSpec is the only format for a new ticket's what (#101).

The method version moved from the project's config (`spec-format`) to the
ticket's state (`what`). A ticket that leaves CLASSIFY records
`what: openspec`, and DEFINE accepts only an OpenSpec change for it; a ticket
whose state has no `what` was classified before, and keeps the PRD path, its
rules and its receipts until CLOSEOUT. `spec-format` left the schema: a config
that still has it loads with a warning. `/daw-init` asks nothing.

Every test runs the real scripts on a temporary repository or reads the
installed files: no model runs.
"""
import importlib.util
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "daw", "scripts")
TRANSITION = os.path.join(SCRIPTS, "transition.py")
GRAPH_PATH = os.path.join(ROOT, "daw", "rules", "transition-graph.json")
VALIDATE_PRD = os.path.join(SCRIPTS, "validate_prd.py")
VALIDATE_SPEC = os.path.join(SCRIPTS, "validate_spec.py")
TICKET = "FEAT-001"
CHANGE = "openspec/changes/feat-001-invoice-export"

sys.path.insert(0, SCRIPTS)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


vt = _load("vt_retire", os.path.join(SCRIPTS, "validate-transition.py"))
with open(GRAPH_PATH, encoding="utf-8") as _fh:
    GRAPH = json.load(_fh)
# The change and the spec fixtures #99's tests were written on, reused rather
# than copied: one fixture, so the two suites judge the same documents.
OSD = _load("osd_retire", os.path.join(ROOT, "tests", "test_openspec_define.py"))


def entry(src, dst, action="x", **extra):
    return {"timestamp": "2026-08-06T10:00:00Z", "from": src, "to": dst, "action": action,
            **extra}


def state(phase, ticket=TICKET, what=None, history=None, tier="FEATURE", **extra):
    s = {"phase": phase, "tier": tier, "ticket": ticket, "title": "ticket %s" % ticket,
         "gates": {}, "history": history or []}
    if what is not None:
        s["what"] = what
    s.update(extra)
    return s


def refusal(old, new, **kw):
    try:
        vt.validate(old, new, GRAPH, **kw)
        return None
    except vt.Block as exc:
        return str(exc)


def step(state_path, *args):
    args = list(args)
    if "--ticket" in args and "--title" not in args:
        args += ["--title", "a test ticket"]
    return subprocess.run([sys.executable, TRANSITION, "--state", state_path,
                           "--graph", GRAPH_PATH, *args, "--write"],
                          capture_output=True, text=True, cwd=os.path.dirname(state_path))


def classified(tmp_path):
    """IDLE → CLASSIFY → DEFINE through the sanctioned helper."""
    p = str(tmp_path / ".daw-state.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"phase": "IDLE", "tier": None, "ticket": None, "gates": {},
                   "history": []}, fh)
    r = step(p, "--to", "CLASSIFY", "--tier", "FEATURE", "--ticket", TICKET,
             "--action", "classify")
    assert r.returncode == 0, r.stderr[-400:]
    assert json.load(open(p, encoding="utf-8")).get("what") is None, \
        "the method version is recorded when the ticket LEAVES CLASSIFY, not on the way in"
    (tmp_path / ".daw-work").mkdir(exist_ok=True)
    (tmp_path / ".daw-work" / ("context-check-%s.md" % TICKET)).write_text(
        "Nothing to report: the context file matches the repo.\n", encoding="utf-8")
    r = step(p, "--to", "DEFINE", "--action", "define")
    assert r.returncode == 0, r.stderr[-400:]
    return p


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "proj"
    for sub in ("prd", "specs", "reports"):
        (r / "docs" / "daw" / sub).mkdir(parents=True)
    OSD.write_change(r)
    return r


def write_state(repo, what=None, phase="DEFINE"):
    (repo / ".daw-state.json").write_text(json.dumps(state(phase, what=what)))


def define_gate(repo, what=None):
    s = {"ticket": TICKET, "tier": "FEATURE"}
    if what is not None:
        s["what"] = what
    return vt._prd_receipt_missing(os.path.realpath(str(repo)), s)


def validate_change(repo):
    return subprocess.run([sys.executable, VALIDATE_PRD, str(repo / CHANGE), "--tier", "FEATURE"],
                          capture_output=True, text=True, cwd=str(repo))


def validate_spec(repo, text, tier="FEATURE", name=None):
    path = repo / "docs" / "daw" / "specs" / (name or "spec-%s.md" % TICKET)
    path.write_text(text, encoding="utf-8")
    return subprocess.run([sys.executable, VALIDATE_SPEC, str(path), "--tier", tier],
                          capture_output=True, text=True, cwd=str(repo))


def failed(out, rule):
    return [ln for ln in out.stdout.splitlines() if "❌" in ln and rule in ln]


# ── C1: a new FEATURE records `what: openspec` and DEFINE takes only a change ──

def test_c1_leaving_classify_records_what_openspec(tmp_path):
    p = classified(tmp_path)
    d = json.load(open(p, encoding="utf-8"))
    assert d["phase"] == "DEFINE"
    assert d.get("what") == "openspec", d
    assert d["history"][-1].get("what") == "openspec", \
        "the edge carries the method version, so a pause and its resume can restore it"


def test_c1_idle_resets_what_and_a_resume_restores_it(tmp_path):
    p = classified(tmp_path)
    r = step(p, "--to", "IDLE", "--action", "pause: back tomorrow")
    assert r.returncode == 0, r.stderr[-400:]
    assert json.load(open(p, encoding="utf-8")).get("what") is None
    r = step(p, "--to", "DEFINE", "--action", "resume: picking it up")
    assert r.returncode == 0, r.stderr[-400:]
    assert json.load(open(p, encoding="utf-8")).get("what") == "openspec", \
        "a paused ticket came back on the legacy path"


def test_c1_the_hook_refuses_what_removed_or_changed_mid_ticket():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET), entry("CLASSIFY", "DEFINE", ticket=TICKET)]
    old = state("DEFINE", what="openspec", history=hist)
    for bad in (None, "daw"):
        new = json.loads(json.dumps(old))
        new["what"] = bad
        if bad is None:
            del new["what"]
        why = refusal(old, new)
        assert why and "what" in why, (bad, why)


def test_c1_the_hook_refuses_what_set_outside_classify():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET), entry("CLASSIFY", "DEFINE", ticket=TICKET)]
    old = state("DEFINE", history=hist)
    new = state("DEFINE", what="openspec", history=hist)
    why = refusal(old, new)
    assert why and "what" in why, why


def test_c1_the_hook_lets_what_be_recorded_on_the_edge_out_of_classify():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET)]
    old = state("CLASSIFY", history=hist)
    new = state("DEFINE", what="openspec",
                history=hist + [entry("CLASSIFY", "DEFINE", ticket=TICKET)])
    assert "`what`" not in (refusal(old, new) or ""), refusal(old, new)


def test_c1_the_hook_refuses_a_write_that_leaves_classify_with_no_what(tmp_path):
    """Null to null on the edge out of CLASSIFY would read as a legacy ticket
    for good, so the hook demands the method version on that edge."""
    p = classified(tmp_path)
    st = json.load(open(p, encoding="utf-8"))
    old = dict(st, phase="CLASSIFY", tier=None, what=None, config=None,
               history=st["history"][:1])
    new = {k: v for k, v in st.items() if k != "what"}
    root = str(tmp_path)
    why = vt.what_missing(root, old, new)
    assert why and "leaving CLASSIFY needs the ticket's method version" in why, why
    assert vt.what_missing(root, old, st) is None
    # A run with no ticket, and an edge back to IDLE, record nothing.
    assert vt.what_missing(root, old, dict(new, ticket=None)) is None
    # Through the hook, as a plain Write of the state file.
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(old, fh)
    try:
        why = vt.decide_pre(p, GRAPH_PATH, "Write", {"file_path": p, "content": json.dumps(new)},
                            [p], repo=root)
    except vt.Block as exc:
        why = str(exc)
    assert why and "method version" in why, why


def test_c1_the_hook_refuses_what_at_idle():
    new = {"phase": "IDLE", "tier": None, "ticket": None, "gates": {}, "history": [],
           "what": "openspec"}
    why = refusal(dict(new, what=None), new)
    assert why and "what" in why, why


def test_c1_the_define_gate_opens_on_the_change_and_ignores_a_prd_beside_it(repo):
    write_state(repo, what="openspec")
    out = validate_change(repo)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr
    (repo / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text("# PRD\n")
    assert define_gate(repo, what="openspec") is None, \
        "a PRD on disk still wins over the change for a ticket with what: openspec"


def test_c1_the_define_gate_refuses_a_prd_and_asks_for_the_change(repo, tmp_path):
    r = tmp_path / "prdonly"
    (r / "docs" / "daw" / "prd").mkdir(parents=True)
    (r / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text("# PRD\n")
    why = define_gate(r, what="openspec")
    assert why and "OpenSpec change" in why and "daw-create-prd" in why, why


def test_c1_a_fix_rca_still_wins_over_a_stray_change_with_what_openspec(repo):
    # A FIX's what is its RCA (`fix-<ticket>.md`), which the define gate
    # seals; a change folder beside it must not supply the coverage the
    # verdict reads, `what: openspec` or not.
    write_state(repo, what="openspec")
    daw_change = _load("change_fix_retire", os.path.join(SCRIPTS, "daw_change.py"))
    assert daw_change.define_change(str(repo), TICKET) == CHANGE
    (repo / "docs" / "daw" / "prd" / ("fix-%s.md" % TICKET)).write_text("# RCA\n")
    assert daw_change.define_change(str(repo), TICKET) is None, \
        "a stray change took over a FIX ticket's sealed RCA"


def test_c1_what_of_reads_no_prd_for_a_what_openspec_ticket_with_no_change(tmp_path):
    # The define gate refuses such a ticket before anything reads its what;
    # the accessor still must not hand a PRD no gate sealed to a reader.
    r = tmp_path / "prdonly"
    (r / "docs" / "daw" / "prd").mkdir(parents=True)
    (r / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)).write_text(
        "- FR-01: x\n- AC-01 (FR-01): WHEN x, THE system SHALL y.\n")
    daw_change = _load("change_whatof_retire", os.path.join(SCRIPTS, "daw_change.py"))
    what, source = daw_change.what_of(str(r), TICKET)
    assert source and source.endswith("prd-%s.md" % TICKET), \
        "a legacy ticket (no `what`) no longer reads its PRD"
    write_state(r, what="openspec")
    assert daw_change.what_of(str(r), TICKET) == (None, None), \
        "what_of read a PRD for a `what: openspec` ticket"


def test_c1_the_spec_of_a_new_feature_is_held_to_the_openspec_bridge(repo):
    write_state(repo, what="openspec", phase="PLAN")
    out = validate_spec(repo, OSD.SPEC_FEAT)
    assert failed(out, "F-SPEC-OS-01"), out.stdout[-2000:] + out.stderr
    out = validate_spec(repo, OSD.linked(OSD.SPEC_FEAT))
    assert not failed(out, "F-SPEC-OS-01"), out.stdout[-2000:]
    assert "✅ F-SPEC-OS-01" in out.stdout, out.stdout[-2000:]


def test_c1_an_unreadable_state_is_never_read_as_the_legacy_path(repo):
    (repo / ".daw-state.json").write_text("{not json")
    out = validate_spec(repo, OSD.linked(OSD.SPEC_FEAT))
    assert out.returncode != 0
    rows = failed(out, "F-SPEC-OS")
    assert rows and ".daw-state.json" in rows[0], out.stdout[-2000:] + out.stderr


# ── C2: a ticket with no `what` keeps the PRD path and the same receipts ─────

SEAL = _load("seal_retire", os.path.join(ROOT, "tests", "test_openspec_seal.py"))
receipt_mod = _load("receipt_retire", os.path.join(SCRIPTS, "daw_receipt.py"))


@pytest.fixture()
def legacy(tmp_path):
    """A ticket classified before #101, in PLAN: no `what`, its PRD validated."""
    r = tmp_path / "legacy"
    for sub in ("prd", "specs", "reports"):
        (r / "docs" / "daw" / sub).mkdir(parents=True)
    prd = r / "docs" / "daw" / "prd" / ("prd-%s.md" % TICKET)
    prd.write_text(SEAL.PRD, encoding="utf-8")
    (r / ".daw-state.json").write_text(json.dumps(state("PLAN", gates={"define": True})))
    out = subprocess.run([sys.executable, VALIDATE_PRD, str(prd), "--tier", "FEATURE"],
                         capture_output=True, text=True, cwd=str(r))
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr
    return r


def test_c2_a_state_with_no_what_reads_as_a_legacy_ticket(legacy):
    assert receipt_mod.ticket_what(str(legacy)) is None
    assert receipt_mod.what_of_state(state("PLAN")) is None
    assert receipt_mod.what_of_state(state("PLAN", what="openspec")) == "openspec"
    assert receipt_mod.what_of_state(state("PLAN", what="daw")) == "unknown"


def _ticket_on_its_branch(tmp_path, body):
    """A repository on `feat/FEAT-001-x` whose ticket's state is `body`, in
    `daw/tickets/FEAT-001/state.json` (#102), and no legacy state file."""
    r = tmp_path / "onbranch"
    r.mkdir(parents=True)
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "init", "-q", "-b", "feat/FEAT-001-x", str(r)], check=True, env=env)
    folder = r / "daw" / "tickets" / TICKET
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(body, encoding="utf-8")
    return r


def test_c1_the_what_is_read_from_the_tickets_state_on_its_branch(tmp_path, monkeypatch):
    """The one reader asks the resolver where the state is: a ticket whose
    state lives in its folder is read there, never taken for "no ticket"
    because the legacy file is absent."""
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    r = _ticket_on_its_branch(tmp_path, json.dumps(state("PLAN", what="openspec")))
    assert receipt_mod.ticket_what(str(r)) == "openspec"
    r2 = _ticket_on_its_branch(tmp_path / "b", "{not json")
    assert receipt_mod.ticket_what(str(r2)) == "unknown"


def test_c2_the_legacy_spec_is_validated_against_its_prd_as_before(legacy):
    out = validate_spec(legacy, SEAL.SPEC)
    assert out.returncode == 0, out.stdout[-2500:] + out.stderr
    assert "F-SPEC-OS" not in out.stdout, "a legacy ticket was held to the OpenSpec bridge"
    assert "✅ F-SPEC-01: all" in out.stdout and "from the PRD" in out.stdout, out.stdout[-2000:]
    spec = legacy / "docs" / "daw" / "specs" / ("spec-%s.md" % TICKET)
    name = "spec-validated-" + receipt_mod.digest_of(spec.read_text(encoding="utf-8"))
    assert (legacy / ".daw-sessions" / name).is_file(), \
        "the legacy spec's receipt is not the digest of its own bytes, as it always was"


def test_c2_its_gates_open_on_the_same_receipts(legacy):
    assert validate_spec(legacy, SEAL.SPEC).returncode == 0
    root = os.path.realpath(str(legacy))
    s = json.load(open(os.path.join(root, ".daw-state.json")))
    assert vt._prd_receipt_missing(root, s) is None, "the legacy PRD's receipt no longer opens define"
    assert vt._spec_receipt_missing(root, s) is None, "the legacy spec's receipt no longer opens spec"


def test_c2_a_prd_on_disk_still_wins_over_a_change_for_a_legacy_ticket(legacy):
    OSD.write_change(legacy)
    daw_change = _load("change_retire", os.path.join(SCRIPTS, "daw_change.py"))
    assert daw_change.define_change(str(legacy), TICKET) is None
    root = os.path.realpath(str(legacy))
    assert vt._prd_receipt_missing(root, json.load(open(os.path.join(root, ".daw-state.json")))) \
        is None, "a change beside a legacy ticket's sealed PRD took over the define gate"


def test_c2_a_legacy_ticket_moves_through_the_hook_without_what():
    hist = [entry("IDLE", "CLASSIFY", ticket=TICKET), entry("CLASSIFY", "DEFINE", ticket=TICKET),
            entry("DEFINE", "PLAN", ticket=TICKET)]
    old = state("PLAN", history=hist)
    new = state("PLAN", history=hist, gates={"spec": True})
    assert "`what`" not in (refusal(old, new) or ""), refusal(old, new)


# ── C3: a config with `spec-format` loads, warns, and drops the key ──────────

DAW_CONFIG = os.path.join(SCRIPTS, "daw_config.py")


def config_module():
    return _load("config_retire", DAW_CONFIG)


def show_config(repo, home):
    env = dict(os.environ, HOME=str(home))
    return subprocess.run([sys.executable, DAW_CONFIG, "--repo", str(repo)],
                          capture_output=True, text=True, env=env)


@pytest.mark.parametrize("value", ["daw", "openspec"])
def test_c3_a_config_with_spec_format_loads_and_warns(tmp_path, value):
    repo, home = tmp_path / "r", tmp_path / "home"
    (repo / ".daw").mkdir(parents=True)
    home.mkdir()
    (repo / ".daw" / "config.yml").write_text("version: 1\nspec-format: %s\n" % value)
    out = show_config(repo, home)
    assert out.returncode == 0, out.stderr
    assert "spec-format" in out.stderr and "no longer does anything" in out.stderr, out.stderr
    assert ".daw/config.yml" in out.stderr, "the warning does not name the file: " + out.stderr
    other = tmp_path / "other"
    (other / ".daw").mkdir(parents=True)
    (other / ".daw" / "config.yml").write_text("version: 1\nspec-format: something-else\n")
    assert show_config(other, home).stderr.replace(str(other), str(repo)) == out.stderr, \
        "the warning prints the value, not only the file and the key: " + out.stderr
    assert "spec-format" not in out.stdout, out.stdout
    assert "version: 1" in out.stdout, out.stdout


def test_c3_the_effective_config_has_no_spec_format(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "r"
    (repo / ".daw").mkdir(parents=True)
    (repo / ".daw" / "config.yml").write_text("version: 2\nspec-format: daw\nforge: azure\n")
    mod = config_module()
    data = mod.load(str(repo))
    assert {k: v for k, v in data.items() if k not in ("tickets", "verify", "limits", "run", "parallel", "split")} == {"version": 2, "forge": "azure"}, data
    assert "spec-format" in capsys.readouterr().err
    assert not hasattr(mod, "spec_format"), "daw_config.spec_format() is still there to read"


def test_c3_a_user_level_spec_format_is_warned_about_not_refused(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    (home / ".daw").mkdir(parents=True)
    (home / ".daw" / "config.yml").write_text("version: 1\nspec-format: openspec\n")
    monkeypatch.setenv("HOME", str(home))
    repo = tmp_path / "r"
    (repo / ".daw").mkdir(parents=True)
    (repo / ".daw" / "config.yml").write_text("version: 1\n")
    data = config_module().load(str(repo))
    assert "spec-format" not in data, data
    err = capsys.readouterr().err
    assert "spec-format" in err and "config.yml" in err, err


def test_c3_a_workspace_file_read_from_the_forge_warns_too(capsys):
    # The workspace's file (#100) is read from the forge as text, through
    # `read_text`: it is dropped and warned about under its label, as a file is.
    data = config_module().read_text("version: 1\nspec-format: openspec\n",
                                     "acme/ws@%s:.daw/config.yml" % ("a" * 40))
    assert data == {"version": 1}, data
    err = capsys.readouterr().err
    assert "spec-format" in err and "acme/ws@" in err, err


def test_c3_the_schema_no_longer_has_the_key_and_other_unknown_keys_stay_invalid(tmp_path,
                                                                               monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    schema = json.load(open(os.path.join(ROOT, "daw", "config.schema.json"), encoding="utf-8"))
    assert "spec-format" not in schema["properties"]
    assert "spec-format" not in schema["description"]
    repo = tmp_path / "r"
    (repo / ".daw").mkdir(parents=True)
    (repo / ".daw" / "config.yml").write_text("version: 1\nspec-formats: daw\n")
    mod = config_module()
    with pytest.raises(mod.Invalid):
        mod.load(str(repo))


def test_c3_with_no_config_nothing_promises_spec_format(tmp_path):
    repo, home = tmp_path / "r", tmp_path / "home"
    repo.mkdir()
    home.mkdir()
    out = show_config(repo, home)
    assert out.returncode == 0 and "spec-format" not in out.stdout + out.stderr, out.stdout


# ── C4: /daw-init asks nothing about a format and lays out openspec/ ─────────

INIT = os.path.join(SCRIPTS, "daw_init.py")


def init(repo, *args, home=None):
    env = dict(os.environ)
    if home is not None:
        env["HOME"] = str(home)
    return subprocess.run([sys.executable, INIT, "--repo", str(repo), *args],
                          capture_output=True, text=True, env=env)


def test_c4_init_writes_only_the_version_and_lays_out_openspec(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    out = init(repo, home=tmp_path)
    assert out.returncode == 0, out.stderr
    config = (repo / ".daw" / "config.yml").read_text()
    assert "spec-format" not in config and "version: 1" in config, config
    assert "spec-format" not in out.stdout + out.stderr, out.stdout + out.stderr
    assert (repo / "openspec" / "project.md").is_file()
    assert (repo / "openspec" / "specs").is_dir() and (repo / "openspec" / "changes").is_dir()
    assert "openspec init" in out.stdout, "init does not suggest `openspec init`: " + out.stdout
    assert {k: v for k, v in config_module().load(str(repo)).items() if k not in ("tickets", "verify", "limits", "run", "parallel", "split")} == {
        "version": 1}


def test_c4_init_takes_no_format_flag_and_no_detect(tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    for args in (("--spec-format", "daw"), ("--spec-format", "openspec"), ("--detect",)):
        out = init(repo, *args)
        assert out.returncode == 2, (args, out.stdout, out.stderr)
    assert not (repo / ".daw").exists()


def test_c4_an_existing_openspec_folder_is_left_and_not_re_initialised(tmp_path):
    repo = tmp_path / "proj"
    (repo / "openspec" / "changes").mkdir(parents=True)
    out = init(repo, home=tmp_path)
    assert out.returncode == 0, out.stderr
    assert not (repo / "openspec" / "project.md").exists()
    assert "openspec init" not in out.stdout, out.stdout


def test_c4_init_never_runs_openspec_itself():
    source = open(INIT, encoding="utf-8").read()
    # The command it proposes for `tests.levels.e2e` (#250) is text it writes, once.
    assert source.count('"command": "npx playwright test"') == 1
    source = source.replace('"command": "npx playwright test"', "")
    for word in ("subprocess", "npx", "os.system", "FORMATS", "def detect"):
        assert word not in source, "daw_init.py still has %r" % word


def test_c4_the_skill_asks_no_question_about_a_format():
    skill = open(os.path.join(ROOT, "skills", "daw-init", "SKILL.md"), encoding="utf-8").read()
    for word in ("spec-format", "--detect", "spec format"):
        assert word not in skill, "skills/daw-init/SKILL.md still has %r" % word
    assert "openspec init" in skill and "daw_init.py --repo ." in skill


# ── C5: nothing installed offers `spec-format`; the PRD format is one page ───

INSTALLED = ("daw", "skills", "agents", "adapters")
LEGACY = os.path.join(ROOT, "daw", "LEGACY-PRD.md")
# The PRD template's own lines, and the PRD variant of the spec's header row:
# what makes a text a description of the PRD format rather than a mention.
PRD_FORMAT = ("# PRD {ticket}: [Title]", "| PRD loops | 0 |", "## Functional Requirements\n- FR-01:",
              "| PRD | docs/daw/prd/prd-{ticket}.md |", "## Coverage: PRD → blocks")
# The one installed file that may name the key: the table that retires it.
# The legacy page names it too: it says the setting is retired.
MAY_NAME_THE_KEY = {os.path.join("daw", "scripts", "daw_config.py"),
                    os.path.join("daw", "LEGACY-PRD.md")}


def _installed_texts():
    for top in INSTALLED:
        for base, _, files in os.walk(os.path.join(ROOT, top)):
            if "__pycache__" in base:
                continue
            for name in files:
                path = os.path.join(base, name)
                try:
                    with open(path, encoding="utf-8") as fh:
                        yield os.path.relpath(path, ROOT), fh.read()
                except (UnicodeDecodeError, OSError):
                    continue


def test_c5_no_installed_file_offers_spec_format():
    offending = [rel for rel, text in _installed_texts()
                 if ("spec-format" in text or "spec format" in text.lower())
                 and rel not in MAY_NAME_THE_KEY]
    assert offending == [], "these installed files still offer spec-format: %s" % offending
    for rel in ("README.md", os.path.join("docs", "INSTALL.md")):
        text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        for choice in ("spec-format: daw", "spec-format: openspec", "# or openspec",
                       "spec format the project uses"):
            assert choice not in text, "%s still offers %r" % (rel, choice)


def test_c5_the_prd_format_is_described_only_on_the_legacy_page():
    found = [(rel, line) for rel, text in _installed_texts() for line in PRD_FORMAT
             if line in text and os.path.join(ROOT, rel) != LEGACY]
    assert found == [], "the PRD format is still described in installed files: %s" % found
    legacy = open(LEGACY, encoding="utf-8").read()
    for line in PRD_FORMAT:
        assert line in legacy, "daw/LEGACY-PRD.md does not carry %r" % line
    assert "Retired in 0.58.0; valid only for a ticket whose state has no `what`" in legacy
    others = [os.path.relpath(os.path.join(b, f), ROOT)
              for b, _, fs in os.walk(os.path.join(ROOT, "docs")) for f in fs
              if f.endswith(".md") and os.path.join(b, f) != LEGACY
              and "# PRD {ticket}: [Title]" in open(os.path.join(b, f), encoding="utf-8").read()]
    assert others == [], others


def test_c5_the_skills_point_a_legacy_ticket_to_the_page():
    for rel in ("skills/daw-create-prd/SKILL.md", "skills/daw-create-spec/SKILL.md",
                "skills/daw-validate-prd/SKILL.md"):
        assert ".daw/LEGACY-PRD.md" in open(os.path.join(ROOT, rel), encoding="utf-8").read(), rel
    assert "LEGACY-PRD.md" in open(os.path.join(ROOT, "docs", "INSTALL.md"), encoding="utf-8").read()


def test_c5_the_spec_template_names_the_change_and_only_it():
    skill = open(os.path.join(ROOT, "skills", "daw-create-spec", "SKILL.md"), encoding="utf-8").read()
    assert "OpenSpec variant" not in skill and "— canonical\n\n```markdown\n# Spec" not in skill
    assert skill.count("**OpenSpec change:** openspec/changes/") >= 2, \
        "the spec template and its worked example do not both name the change"


# ── C6: every criterion has its fixtures, and every removed branch a fault ───

REMOVED_BRANCHES = {
    "#101: a PRD on disk wins at the define gate again for a ticket with what: openspec":
        "daw/scripts/validate-transition.py",
    "#101: the OpenSpec bridge is skipped again for a FEATURE with what: openspec":
        "daw/scripts/validate_spec.py",
    "#101: transition.py stops recording what: openspec on the edge out of CLASSIFY":
        "daw/scripts/transition.py",
    "#101: the hook lets `what` be removed or changed mid-ticket":
        "daw/scripts/validate-transition.py",
    "#101: the edge out of CLASSIFY may leave with no `what`":
        "daw/scripts/validate-transition.py",
    "#101: the hook lets a Write leave CLASSIFY with no `what`":
        "daw/scripts/validate-transition.py",
    "#101: a config that still sets spec-format is refused instead of warned about":
        "daw/scripts/daw_config.py",
    "/daw-init writes the retired spec-format into .daw/config.yml again":
        "daw/scripts/daw_init.py",
    "#101: the PRD template is back in an installed skill":
        "skills/daw-create-prd/SKILL.md",
    "#101: a config record written before spec-format retired is refused as tampered":
        "daw/scripts/daw_config.py",
    "#101: what_of reads a PRD for a `what: openspec` ticket with no change":
        "daw/scripts/daw_change.py",
}


def _mutations():
    return _load("mutate_retire", os.path.join(ROOT, "scripts", "mutate.py")).MUTATIONS


def test_c6_every_removed_branch_has_a_fault_in_mutate():
    declared = {label: getattr(fault, "probe", (None, None))[1] for label, fault in _mutations()}
    for label, rel in REMOVED_BRANCHES.items():
        assert label in declared, "scripts/mutate.py has no fault for: %s" % label
        assert declared[label] == rel, (label, declared[label])
    assert not [label for label in declared if "spec_format" in label or "spec-format: openspec"
                in label], "a mutation still targets the retired spec-format branch"


def test_c6_every_fault_still_applies_to_the_tree(tmp_path):
    faults = {label: fault for label, fault in _mutations() if label in REMOVED_BRANCHES}
    for label, fault in faults.items():
        _, rel, old, _new, _last, _parse = fault.probe
        text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        assert old in text, "the fault %r no longer finds what it breaks in %s" % (label, rel)


def test_c6_every_criterion_is_covered_here_without_a_model():
    source = open(os.path.abspath(__file__), encoding="utf-8").read()
    for c in ("c1", "c2", "c3", "c4", "c5", "c6"):
        assert ("def test_%s_" % c) in source, "no test for %s" % c.upper()
    for word in ("anthropic", "opencode run", "claude -p", "--model"):
        assert word not in source.replace('"%s"' % word, ""), word


def test_c6_the_suite_pins_the_new_mutation_total():
    suite = open(os.path.join(ROOT, "scripts", "verify_install.sh"), encoding="utf-8").read()
    import re
    totals = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "suite_totals.py")],
                            capture_output=True, text=True).stdout
    pinned = int(re.search(r"^mutations (\d+)$", totals, re.M).group(1))
    assert pinned == len(_mutations())
