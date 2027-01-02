"""The walk's conductor: one verdict, decided over the forge's answers.

`decide()` is a pure function and these tests pin its order of questions:
a stale index row (child merged, row not done) outranks everything; a next
is offered only when every dependency is MERGED at the forge — never on
another row's recorded status; blocked rows name their blockers; and only
done/declared rows count as out of play.
"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location(
    "fnx", os.path.join(ROOT, "daw/scripts/family_next.py"))
fnx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fnx)

vt_spec = importlib.util.spec_from_file_location(
    "vt", os.path.join(ROOT, "daw/scripts/validate-transition.py"))
vt = importlib.util.module_from_spec(vt_spec)
vt_spec.loader.exec_module(vt)


def rows(*specs):
    lines = ["| Repo | Ticket | Scope | Depends on | Status |",
             "|---|---|---|---|---|"]
    for repo, deps, status in specs:
        lines.append("| acme/%s | T-1 | la parte %s | %s | %s |"
                     % (repo, repo, deps, status))
    return vt.parse_family_rows("\n".join(lines) + "\n")


def test_el_primer_desbloqueado_gana_y_las_dependencias_las_decide_el_forge():
    rs = rows(("pagos", "none", "active"), ("back", "pagos", "pending"))
    # pagos not merged yet -> pagos is next; back waits even though listed after
    v = fnx.decide(rs, {"pagos": None, "back": None})
    assert v["kind"] == "next" and v["repo"] == "acme/pagos"
    # pagos merged (and its row already done) -> back unblocks BY THE MERGE
    rs2 = rows(("pagos", "none", "done"), ("back", "pagos", "pending"))
    v = fnx.decide(rs2, {"pagos": 7, "back": None})
    assert v["kind"] == "next" and v["repo"] == "acme/back"


def test_una_fila_done_en_el_indice_no_desbloquea_sin_merge_en_el_forge():
    # The index CLAIMS pagos is done, the forge shows no merge: back must NOT
    # start on a recorded status — dependencies are satisfied by merges.
    rs = rows(("pagos", "none", "done"), ("back", "pagos", "pending"))
    v = fnx.decide(rs, {"pagos": None, "back": None})
    assert v["kind"] == "waiting", v
    assert v["waits"][0]["on"] == ["pagos"]


def test_el_indice_detras_del_forge_se_corrige_antes_que_nada():
    # pagos merged but its row still says active -> the update outranks the
    # perfectly walkable next step.
    rs = rows(("pagos", "none", "active"), ("back", "pagos", "pending"))
    v = fnx.decide(rs, {"pagos": 7, "back": None})
    assert v["kind"] == "update" and v["repo"] == "acme/pagos" and v["pr"] == 7


def test_dropped_esta_fuera_de_juego_y_todo_cerrado_es_all_done():
    rs = rows(("pagos", "none", "done"),
              ("extra", "none", "dropped: se descartó el alcance"),
              ("back", "pagos", "done"))
    v = fnx.decide(rs, {"pagos": 7, "extra": None, "back": 9})
    assert v["kind"] == "all-done"


def test_280_parts_all_over_and_not_closed_are_unchecked_and_nothing_else_is():
    over = rows(("pagos", "none", "done"), ("extra", "none", "dropped: no"))
    merged = {"pagos": 7, "extra": None}
    assert fnx.decide(over, merged, closed=False) == {"kind": "unchecked"}
    assert fnx.decide(over, merged, closed=True) == {"kind": "all-done"}
    # What comes before the end is answered first, closed or not.
    for status, forge, kind in (("active", None, "next"), ("active", 7, "update")):
        rs = rows(("pagos", "none", status))
        assert fnx.decide(rs, {"pagos": forge}, closed=False)["kind"] == kind
    rs = rows(("pagos", "none", "done"), ("back", "pagos", "pending"))
    assert fnx.decide(rs, {"pagos": None, "back": None}, closed=False)["kind"] == "waiting"


def test_el_set_paralelo_es_solo_lo_que_el_forge_desbloqueo():
    # Two independents plus one blocked: the parallel set carries exactly the
    # two whose dependencies are ALL merged — a blocked row never rides along,
    # and a recorded status buys nothing here either.
    rs = rows(("pagos", "none", "active"), ("catalogo", "none", "pending"),
              ("back", "pagos", "pending"))
    listos = fnx.ready(rs, {"pagos": None, "catalogo": None, "back": None})
    assert [r["repo"] for r in listos] == ["acme/pagos", "acme/catalogo"], listos
    # pagos merges (row now stale): it leaves the set — the stale row is
    # decide()'s business — and its merge is what lets back enter.
    listos = fnx.ready(rs, {"pagos": 3, "catalogo": None, "back": None})
    assert [r["repo"] for r in listos] == ["acme/catalogo", "acme/back"], listos


def test_esperando_nombra_a_cada_bloqueador():
    rs = rows(("pagos", "none", "done"), ("back", "pagos", "pending"),
              ("bff", "back", "pending"))
    # pagos merged+done; back not merged -> back is next... unless back also
    # waits: here back IS unblocked, so first-next wins.
    v = fnx.decide(rs, {"pagos": 4, "back": None, "bff": None})
    assert v["kind"] == "next" and v["repo"] == "acme/back"
    # back also blocked (a second dep never merged) -> waiting names both.
    rs2 = rows(("pagos", "none", "done"), ("back", "pagos, extra", "pending"))
    v = fnx.decide(rs2, {"pagos": 4, "back": None})
    assert v["kind"] == "waiting" and v["waits"][0]["on"] == ["extra"]


def test_dos_filas_con_el_mismo_nombre_corto_se_rechazan():
    rs = rows(("pagos", "none", "active"), ("pagos", "none", "pending"))
    assert fnx._dup_shorts(rs) == ["pagos"]
    assert fnx._dup_shorts(rows(("pagos", "none", "active"),
                                ("back", "pagos", "pending"))) == []


def test_el_bloque_paralelo_existe_solo_con_dos_o_mas_listos():
    rs = rows(("pagos", "none", "active"), ("catalogo", "none", "pending"),
              ("back", "pagos", "pending"))
    listos = fnx.ready(rs, {"pagos": None, "catalogo": None, "back": None})
    block = fnx.parallel_block(listos, "/tmp/sib", "T-1")
    assert block and "EN PARALELO" in block and "2 partes" in block, block
    assert "cd /tmp/sib/pagos" in block and "cd /tmp/sib/catalogo" in block
    assert "back" not in block, "a blocked child rode into the parallel offer"
    solo = fnx.ready(rs, {"pagos": 3, "catalogo": 9, "back": None})
    assert fnx.parallel_block(solo, "/tmp/sib", "T-1") is None, \
        "a single ready part produced a parallel offer"


def _fake_gh(tmp_path, merged_body):
    """A `gh` on PATH: the reachability probe answers `[]`; the question for
    merged pull requests runs `merged_body` (a shell snippet)."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text("#!/bin/sh\n"
                  "case \"$*\" in\n"
                  "  *--state\\ merged*) %s ;;\n"
                  "  *) echo '[]' ;;\n"
                  "esac\n" % merged_body)
    gh.chmod(0o755)
    return str(bindir)


def _walk(monkeypatch, tmp_path, merged_body):
    index = ("| Repo | Ticket | Scope | Depends on | Status |\n"
             "|---|---|---|---|---|\n"
             "| acme/pagos | T-1 | la parte pagos | none | active |\n")
    monkeypatch.setattr(fnx, "_read_index",
                        lambda root, ticket: ("acme/ws", index, None))
    monkeypatch.setenv("PATH", _fake_gh(tmp_path, merged_body)
                       + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setattr("sys.argv", ["family_next.py", "--ticket", "T-1",
                                     "--root", str(tmp_path)])
    return fnx.main()


def test_una_pregunta_fallida_al_forge_no_es_sin_merge(monkeypatch, tmp_path, capsys):
    # A child whose merged pull requests cannot be asked is not "sin merge":
    # the walk refuses its verdict with exit 2 and the forge's own error.
    code = _walk(monkeypatch, tmp_path,
                 "echo 'HTTP 502: forge down' >&2; exit 1")
    out, err = capsys.readouterr()
    assert code == 2, (code, out, err)
    assert "HTTP 502: forge down" in err, err
    assert "sin merge" not in out and "SIGUIENTE" not in out, out


def test_una_salida_que_no_es_json_tampoco_es_sin_merge(monkeypatch, tmp_path, capsys):
    code = _walk(monkeypatch, tmp_path, "echo 'not json'")
    out, err = capsys.readouterr()
    assert code == 2, (code, out, err)
    assert "not JSON" in err, err
    assert "sin merge" not in out, out


def test_una_lista_vacia_sigue_siendo_sin_merge(monkeypatch, tmp_path, capsys):
    code = _walk(monkeypatch, tmp_path, "echo '[]'")
    out, err = capsys.readouterr()
    assert code == 0, (code, out, err)
    assert "sin merge" in out and "SIGUIENTE" in out, out


def test_236_a_record_that_could_not_be_read_is_said_before_the_index_answers(
        monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(fnx, "_read_record", lambda root, ticket: (
        None, "the ticket record could not be read: `git ls-remote` could not be asked"))
    code = _walk(monkeypatch, tmp_path, "echo '[]'")
    out, err = capsys.readouterr()
    assert code == 0 and "SIGUIENTE" in out, (code, out, err)
    assert "family_next: the ticket record could not be read: `git ls-remote`" in err, err


# ── #107: a ticket born in the registry is walked from its record ────────────

import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

import pytest  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, os.path.join(ROOT, "daw", "scripts"))
SCRIPT = os.path.join(ROOT, "daw", "scripts", "family_next.py")


def _git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture()
def split_record(tmp_path, monkeypatch):
    """A repository whose registry holds FEAT-009 split into owner/api (done)
    and owner/web (pending, depending on api). Returns a function that seeds
    the parts it is given."""
    home = tmp_path / "home"
    home.mkdir()
    cfg = home / ".gitconfig"
    cfg.write_text("[user]\n\tname = Tess T\n\temail = tess@example.test\n[commit]\n"
                   "\tgpgsign = false\n[init]\n\tdefaultBranch = main\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    origin = tmp_path / "api.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "api"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "README.md").write_text("# api\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")

    def seed(parts):
        import daw_tickets as dt
        remote, ref = dt.registry(str(repo))
        tip = dt.ensure(str(repo), remote, ref)
        path = "daw/tickets/FEAT-009.md"
        text = dt.render({"id": "FEAT-009", "title": "split", "tier": "FEATURE",
                          "created-by": "t <t@t>", "created": "2026-01-01T00:00:00Z",
                          "parts": parts}, path)
        sha = dt._commit(str(repo), tip, {path: text}, "seed")
        assert dt._push(str(repo), remote, sha) is None
        return repo
    return seed


def _gh(slug, *heads):
    """The fake `gh`'s routes for `slug`: merged PRs from `heads`."""
    out = json.dumps([{"number": 12 + i, "headRefName": h, "state": "MERGED"}
                      for i, h in enumerate(heads)])
    return {"pr list --repo %s --state merged" % slug: {"out": out}}


def _next(repo):
    return subprocess.run([sys.executable, SCRIPT, "--ticket", "FEAT-009", "--root", str(repo)],
                          capture_output=True, text=True)


def test_107_the_record_walk_names_the_second_part_next(tmp_path, monkeypatch, split_record):
    from fakecli import FakeCLI
    repo = split_record([{"repo": "owner/api", "depends": [], "status": "done"},
                         {"repo": "owner/web", "depends": ["owner/api"], "status": "pending"}])
    routes = dict(_gh("owner/api", "feat/FEAT-009-x"), **_gh("owner/web"))
    fakes = FakeCLI(tmp_path, monkeypatch).add("gh", routes).add("az", {})

    r = _next(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    nxt = [l for l in r.stdout.splitlines() if "NEXT" in l]
    assert nxt and "owner/web" in nxt[0], r.stdout
    assert "PR #12" in r.stdout                  # api's merge, as the forge says it
    asked = {c[3] for c in fakes.calls("gh") if c[:2] == ["pr", "list"]}
    assert asked == {"owner/api", "owner/web"}
    assert fakes.calls("az") == []


def test_107_a_pending_row_the_forge_says_merged_is_stale_first(
        tmp_path, monkeypatch, split_record):
    from fakecli import FakeCLI
    repo = split_record([{"repo": "owner/api", "depends": [], "status": "active"},
                         {"repo": "owner/web", "depends": ["owner/api"], "status": "pending"}])
    FakeCLI(tmp_path, monkeypatch).add(
        "gh", dict(_gh("owner/api", "feat/FEAT-009-x"), **_gh("owner/web")))
    r = _next(repo)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "daw.py part FEAT-009 owner/api --status done" in r.stdout, r.stdout
    assert "NEXT" not in r.stdout


def test_107_no_verdict_from_the_forge_is_never_not_merged(tmp_path, monkeypatch, split_record):
    from fakecli import FakeCLI
    repo = split_record([{"repo": "owner/api", "depends": [], "status": "done"},
                         {"repo": "owner/web", "depends": ["owner/api"], "status": "pending"}])
    FakeCLI(tmp_path, monkeypatch).add("gh", {"pr list": {"rc": 1, "err": "HTTP 502: down\n"}})
    r = _next(repo)
    assert r.returncode == 2
    assert "no verdict" in r.stderr and "HTTP 502" in r.stderr, r.stderr
    assert "not merged" not in r.stdout and "NEXT" not in r.stdout
