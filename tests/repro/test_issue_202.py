"""Issue #202: `--check-anchors` must see a moved anchor in a later piece of a multi() mutation.

`multi()` keeps only the first piece's probe, so a mutation whose first piece
still applies and whose second piece's text is gone passes the quick check and
only fails (as "the worker died") in the long run. The reporter expects
`check_anchors()` to fail, naming the mutation and the file of the piece that
is gone.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_mutate():
    spec = importlib.util.spec_from_file_location("mutate_under_test", ROOT / "scripts" / "mutate.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_check_anchors_fails_naming_the_file_of_a_later_multi_piece_that_is_gone(tmp_path, monkeypatch, capsys):
    mutate = _load_mutate()
    (tmp_path / "first.txt").write_text("alpha line\n", encoding="utf-8")
    (tmp_path / "second.txt").write_text("beta line changed\n", encoding="utf-8")
    label = "a two-piece fault whose second piece moved"
    fault = mutate.multi(
        mutate.edit("first.txt", "alpha line", "alpha broken"),
        mutate.edit("second.txt", "beta line\n", "beta broken\n"),
    )
    monkeypatch.setattr(mutate, "ROOT", str(tmp_path))
    monkeypatch.setattr(mutate, "MUTATIONS", [(label, fault)])

    code = mutate.check_anchors()
    out = capsys.readouterr().out

    assert code == 1, out
    assert label in out, out
    assert "second.txt" in out, out
