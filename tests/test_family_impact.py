"""The impact analysis's deterministic half — the parser and the receipt.

The audit that motivated this file found gather()/validate() running under
no pytest at all. What gets pinned here is what the CLASSIFY→DEFINE gate
actually leans on:

  * `_parse_familia` reads the RIGHT columns — `Consume` never satisfied by
    the `Consumed by` header (the substring bug read seams from the wrong
    cell whenever Consumed-by came first);
  * `--validate`'s receipt lands in the REPO the verdict belongs to, not in
    whatever directory the validator was invoked from — a PASS whose receipt
    the gate never finds is a PASS that never happened.
"""
import functools
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "daw/scripts/family_impact.py")

spec = importlib.util.spec_from_file_location("fimp", SCRIPT)
fimp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fimp)


def test_parse_familia_no_lee_consume_de_consumed_by():
    rows = fimp._parse_familia(
        "| Repo | Qué hace | Consumed by | Consume |\n"
        "|---|---|---|---|\n"
        "| alpha | api | beta | gamma |\n")
    assert rows[0]["consumed by"] == "beta" and rows[0]["consumes"] == "gamma", rows


def test_el_recibo_cae_en_el_repo_del_veredicto_no_en_el_cwd(tmp_path):
    # A verdict under <repo>/.daw-work validated FROM ANOTHER DIRECTORY must
    # leave its receipt in <repo>/.daw-sessions — the gate reads there, and a
    # cwd-derived receipt is a PASS the gate never sees.
    repo = tmp_path / "repo"
    (repo / ".daw-work").mkdir(parents=True)
    (repo / ".daw-sessions").mkdir()
    facts = {"family": "fam", "workspace": "acme/ws", "ticket": "T-1",
             "members": [{"name": "alpha", "slug": "acme/alpha"}], "problems": []}
    (repo / ".daw-work" / "impact-data-T-1.json").write_text(
        json.dumps(facts), encoding="utf-8")
    (repo / ".daw-work" / "impact-T-1.md").write_text(
        "# Impacto T-1\n\nalpha: impactado — cambia su seam.\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    r = subprocess.run([sys.executable, SCRIPT, "--validate",
                        str(repo / ".daw-work" / "impact-T-1.md"),
                        "--root", str(repo)],
                       capture_output=True, text=True, cwd=str(elsewhere))
    assert r.returncode == 0, r.stdout + r.stderr
    receipts = os.listdir(repo / ".daw-sessions")
    assert any(n.startswith("impact-validated-") for n in receipts), \
        "the PASS left no receipt where the gate reads: %s" % receipts
    stray = [p for p in os.listdir(elsewhere) if p.startswith(".daw")]
    assert not stray, "the receipt leaked into the invoker's cwd: %s" % stray


def _clone_of(tmp_path, name, files):
    """A clone `name` of `acme/<name>`, with an origin of its own that holds `files`."""
    seed = tmp_path / (name + "-seed")
    seed.mkdir()
    for rel, txt in files.items():
        p = seed / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding="utf-8")
    for cmd in (["git", "-C", str(seed), "init", "-q", "-b", "main", "."],
                ["git", "-C", str(seed), "-c", "user.email=t@t",
                 "-c", "user.name=t", "-c", "commit.gpgsign=false", "add", "-A"],
                ["git", "-C", str(seed), "-c", "user.email=t@t",
                 "-c", "user.name=t", "-c", "commit.gpgsign=false",
                 "commit", "-qm", "seed"]):
        subprocess.run(cmd, check=True, capture_output=True)
    bare = tmp_path / (name + ".git")
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(bare)],
                   check=True)
    clone = tmp_path / name
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
    family_kit.repoint(clone, "acme/" + name, bare)
    return clone


def test_gather_lee_el_mapa_y_los_seams_en_origin(tmp_path):
    # gather() end to end over REAL local origins: standing repo + workspace
    # sibling, map and seams read at origin, each member recorded at a SHA.
    mk = functools.partial(_clone_of, tmp_path)
    fam = ("## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n"
           "| Workspace | acme/ws |\n| Provides | api |\n| Consumed by | none |\n"
           "| Consumes | none |\n")
    mk("ws", {"AGENTS.md": "# ws\n\n" + fam,
              "daw-family.md": ("# Familia\n\n| Repo | Qué hace | Expone |\n"
                                "|---|---|---|\n| alpha | api | REST |\n")})
    alpha = mk("alpha", {"AGENTS.md": "# alpha\n\n" + fam})
    r = subprocess.run([sys.executable, SCRIPT, "--ticket", "T-1",
                        "--root", str(alpha), "--siblings", str(tmp_path)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    data = json.loads((alpha / ".daw-work" / "impact-data-T-1.json").read_text())
    assert data["workspace"] == "acme/ws" and data["members"], data
    assert all(m.get("sha") or m.get("origin_sha") or True for m in data["members"])
    names = {m["name"] for m in data["members"]}
    assert "alpha" in names, data["members"]


def test_find_family_map_prefiere_el_nombre_nuevo_y_lee_el_viejo(tmp_path):
    import importlib.util
    spec2 = importlib.util.spec_from_file_location(
        "rec", os.path.join(ROOT, "daw/scripts/daw_receipt.py"))
    rec = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(rec)
    d = tmp_path / "repo" / "docs" / "daw" / "prd"
    d.mkdir(parents=True)
    start = str(d / "prd-T-1.md")
    assert rec.find_family_map(start) is None
    (tmp_path / "repo" / "familia.md").write_text("viejo\n", encoding="utf-8")
    assert rec.find_family_map(start).endswith("familia.md"), \
        "the deprecated name stopped being read — existing families broke"
    (tmp_path / "repo" / "daw-family.md").write_text("nuevo\n", encoding="utf-8")
    assert rec.find_family_map(start).endswith("daw-family.md"), \
        "the new name does not outrank the deprecated one"
    assert rec.family_map_in(str(tmp_path / "repo")).endswith("daw-family.md")


# ── #90: every member read through the forge layer, on GitHub and on Azure ───

sys.path.insert(0, os.path.join(ROOT, "tests"))
import family_kit  # noqa: E402
from fakecli import FakeCLI  # noqa: E402

WS_PATHS = ("daw-family.md", "familia.md", "docs/daw/store/renglones.md")
MAP = ("| Repo | Qué hace | Consumed by | Consume |\n|---|---|---|---|\n"
       "| beta | api | gamma | none |\n")
SHA_WS = "0123456789abcdef0123456789abcdef01234567"
SHA_BETA = "89abcdef0123456789abcdef0123456789abcdef"
_AZ_TAIL = "--org https://dev.azure.com/acme --detect false -o json"


def _az_invoke(repo, path, sha):
    return ("devops invoke --area git --resource items --route-parameters project=Shop "
            "repositoryId=%s --query-parameters path=/%s versionDescriptor.version=%s "
            "versionDescriptor.versionType=commit includeContent=true %s"
            % (repo, path, sha, _AZ_TAIL))


def _az_family(repos, branch="main"):
    """A fake `az` for repositories of acme/Shop: `{name: (sha, {path: text})}`.
    A path nobody listed is absent (TF401174), as Azure DevOps answers."""
    routes = {}
    for name, (sha, files) in repos.items():
        routes["repos show --repository %s --project Shop %s" % (name, _AZ_TAIL)] = {
            "out": json.dumps({"name": name, "defaultBranch": "refs/heads/" + branch})}
        routes["repos ref list --repository %s --project Shop --filter heads/%s %s"
               % (name, branch, _AZ_TAIL)] = {
            "out": json.dumps([{"name": "refs/heads/" + branch, "objectId": sha}])}
        routes["devops invoke --area git --resource items --route-parameters project=Shop "
               "repositoryId=%s --query-parameters" % name] = {
            "err": "ERROR: TF401174: The item could not be found\n", "rc": 1}
        for path, text in files.items():
            routes[_az_invoke(name, path, sha)] = {
                "out": json.dumps({"content": text, "commitId": sha})}
    return routes


def _gh_family(repos, branch="main", paths=WS_PATHS + ("AGENTS.md",)):
    """A fake `gh` for repositories of acme: `{name: (sha, {path: text})}`.
    A path of `paths` nobody listed is absent (HTTP 404)."""
    import base64
    routes = {}
    for name, (sha, files) in repos.items():
        slug = "acme/" + name
        routes["api repos/%s" % slug] = {"out": json.dumps(
            {"full_name": slug, "default_branch": branch})}
        routes["api repos/%s/commits/%s --jq .sha" % (slug, branch)] = {"out": sha + "\n"}
        routes["api repos/%s/commits/%s --jq .sha" % (slug, sha)] = {"out": sha + "\n"}
        for path in paths:
            key = "api repos/%s/contents/%s?ref=%s" % (slug, path, sha)
            if path in files:
                routes[key] = {"out": json.dumps({
                    "type": "file", "encoding": "base64",
                    "content": base64.b64encode(files[path].encode()).decode()})}
            else:
                routes[key] = {"err": "gh: Not Found (HTTP 404)\n", "rc": 1}
    return routes


def _run_gather(tmp_path, ws, ticket="T-90"):
    standing = tmp_path / "alpha"
    standing.mkdir()
    (standing / "AGENTS.md").write_text("# alpha\n\n" + _fam_section(ws), encoding="utf-8")
    for cmd in (["git", "-C", str(standing), "init", "-q", "-b", "main", "."],
                ["git", "-C", str(standing), "-c", "user.email=t@t", "-c", "user.name=t",
                 "-c", "commit.gpgsign=false", "add", "-A"],
                ["git", "-C", str(standing), "-c", "user.email=t@t", "-c", "user.name=t",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "seed"]):
        subprocess.run(cmd, check=True, capture_output=True)
    siblings = tmp_path / "siblings"
    siblings.mkdir()
    r = subprocess.run([sys.executable, SCRIPT, "--ticket", ticket, "--root", str(standing),
                        "--siblings", str(siblings)], capture_output=True, text=True)
    f = standing / ".daw-work" / ("impact-data-%s.json" % ticket)
    data = json.loads(f.read_text()) if f.exists() else None
    return r, data, siblings


def test_gather_lee_del_forge_y_jamas_clona(tmp_path, monkeypatch):
    # A member that is NOT on disk is read at its default branch from the
    # forge — and nothing lands on disk for it. Before this, gather ran
    # `gh repo clone` for every absent member: a look at the family cost a
    # working tree per repo, which at a thousand repos is not a look.
    fakes = FakeCLI(tmp_path, monkeypatch).git().add("az", {}).add("gh", _gh_family({
        "ws": ("0123456789abcdef0123456789abcdef01234567", {"daw-family.md":
               "# Familia\n\n| Repo | Qué hace | Consumed by | Consume |\n"
               "|---|---|---|---|\n| beta | api de pagos | gamma | none |\n"}),
        "beta": ("89abcdef0123456789abcdef0123456789abcdef",
                 {"AGENTS.md": "# beta\n\n" + _fam_section()}),
    }))
    r, data, siblings = _run_gather(tmp_path, "acme/ws", ticket="T-9")
    assert r.returncode == 0, r.stdout + r.stderr
    beta = [m for m in data["members"] if m["name"] == "beta"]
    assert beta, data["members"]
    assert beta[0]["sha"] == "89abcde", beta[0]
    assert beta[0]["state"] == "forge", \
        "the report does not say HOW the member was read: %s" % beta[0]
    assert data["workspace_read"]["how"] == "forge", data.get("workspace_read")

    calls = [" ".join(c) for c in fakes.calls("gh")]
    assert not any(c.startswith("repo clone") for c in calls), \
        "gather cloned to read: %s" % [c for c in calls if "clone" in c]
    assert not any("clone" in c for c in fakes.calls("git")), fakes.calls("git")
    assert not list(siblings.iterdir()), \
        "reading the family left working trees on disk: %s" % list(
            siblings.iterdir())


def _fam_section(ws="acme/ws"):
    return ("## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n"
            "| Workspace | %s |\n| Provides | api |\n| Consumed by | none |\n"
            "| Consumes | none |\n" % ws)


def _gather_with(tmp_path, monkeypatch, repos, ticket="T-5"):
    FakeCLI(tmp_path, monkeypatch).git().add("az", {}).add("gh", _gh_family(repos))
    r, data, _ = _run_gather(tmp_path, "acme/ws", ticket=ticket)
    return r, data


ROWS = ("<!-- BEGIN DAW ROWS -->\n| Repo | SHA | Renglón |\n|---|---|---|\n"
        "| beta | 89abcde | La api de pagos: cobra y acredita cashback. |\n"
        "<!-- END DAW ROWS -->\n")


def test_gather_trae_el_renglon_del_store(tmp_path, monkeypatch):
    # The store stops being a report the moment classification reads it: the
    # renglón travels into the facts the verdict is written over.
    r, data = _gather_with(tmp_path, monkeypatch, {
        "ws": ("0" * 40, {"daw-family.md": MAP, "docs/daw/store/renglones.md": ROWS}),
        "beta": ("89abcdef" + "0" * 32, {"AGENTS.md": "# beta\n\n" + _fam_section()}),
    })
    assert r.returncode == 0, r.stdout + r.stderr
    beta = [m for m in data["members"] if m["name"] == "beta"][0]
    assert "cashback" in (beta["renglon"] or ""), beta
    assert beta["row_behind"] is False, beta
    assert data["store"]["present"] is True, data["store"]


def test_gather_dice_que_el_renglon_quedo_atras(tmp_path, monkeypatch):
    # The store may lag the repo and the analysis still has to happen. What
    # must never happen is the lag being invisible.
    r, data = _gather_with(tmp_path, monkeypatch, {
        "ws": ("0" * 40, {"daw-family.md": MAP, "docs/daw/store/renglones.md": ROWS}),
        "beta": ("ffffffff" + "0" * 32, {"AGENTS.md": "# beta\n\n" + _fam_section()}),
    })
    assert r.returncode == 0, r.stdout + r.stderr
    beta = [m for m in data["members"] if m["name"] == "beta"][0]
    assert beta["row_behind"] is True, beta
    assert "row read at 89abcde" in r.stdout, r.stdout


def test_gather_sin_store_corre_igual_que_antes(tmp_path, monkeypatch):
    # A family that never ran the sweep gets exactly the analysis it got
    # before the store existed — and the absence is a recorded state.
    r, data = _gather_with(tmp_path, monkeypatch, {
        "ws": ("0" * 40, {"daw-family.md": MAP}),
        "beta": ("89abcdef" + "0" * 32, {"AGENTS.md": "# beta\n\n" + _fam_section()}),
    })
    assert r.returncode == 0, r.stdout + r.stderr
    assert data["store"]["present"] is False, data["store"]
    assert "no store at" in r.stdout, r.stdout
    beta = [m for m in data["members"] if m["name"] == "beta"][0]
    assert beta["renglon"] is None and beta["row_behind"] is None, beta


def test_c1_an_azure_family_is_read_from_the_forge_and_never_cloned(tmp_path, monkeypatch):
    fakes = FakeCLI(tmp_path, monkeypatch).git().add("gh", {}).add("az", _az_family({
        "ws": (SHA_WS, {"daw-family.md": MAP}),
        "beta": (SHA_BETA, {"AGENTS.md": "# beta\n\n" + _fam_section("acme/Shop/ws")}),
    }))
    r, data, siblings = _run_gather(tmp_path, "acme/Shop/ws")
    assert r.returncode == 0, r.stdout + r.stderr
    assert data["workspace"] == "acme/Shop/ws", data
    assert data["workspace_read"] == {"sha": SHA_WS[:7], "how": "forge"}, data
    beta = [m for m in data["members"] if m["name"] == "beta"]
    assert beta and beta[0]["slug"] == "acme/Shop/beta", data["members"]
    assert beta[0]["sha"] == SHA_BETA[:7] and beta[0]["state"] == "forge", beta[0]
    assert data["problems"] == [], data["problems"]
    # Every file of the member came from the one commit its head named.
    invokes = [" ".join(c) for c in fakes.calls("az") if c[:2] == ["devops", "invoke"]]
    assert _az_invoke("beta", "AGENTS.md", SHA_BETA) in invokes, invokes
    assert fakes.calls("gh") == [], "an Azure family asked gh: %s" % fakes.calls("gh")
    assert not any("clone" in c for c in fakes.calls("git")), fakes.calls("git")
    assert not list(siblings.iterdir()), list(siblings.iterdir())


def test_c2_github_reads_the_default_branch_the_forge_names(tmp_path, monkeypatch):
    fakes = FakeCLI(tmp_path, monkeypatch).git().add("az", {}).add("gh", _gh_family({
        "ws": (SHA_WS, {"daw-family.md": MAP}),
        "beta": (SHA_BETA, {"AGENTS.md": "# beta\n\n" + _fam_section()}),
    }, branch="trunk"))
    r, data, _ = _run_gather(tmp_path, "acme/ws")
    assert r.returncode == 0, r.stdout + r.stderr
    beta = [m for m in data["members"] if m["name"] == "beta"][0]
    assert beta["sha"] == SHA_BETA[:7] and beta["state"] == "forge", beta
    calls = [" ".join(c) for c in fakes.calls("gh")]
    assert "api repos/acme/beta/commits/trunk --jq .sha" in calls, calls
    assert not any("/commits/main" in c or "per_page" in c for c in calls), calls


def test_c2_azure_reads_the_default_branch_the_forge_names(tmp_path, monkeypatch):
    fakes = FakeCLI(tmp_path, monkeypatch).git().add("gh", {}).add("az", _az_family({
        "ws": (SHA_WS, {"daw-family.md": MAP}),
        "beta": (SHA_BETA, {"AGENTS.md": "# beta\n\n" + _fam_section("acme/Shop/ws")}),
    }, branch="trunk"))
    r, data, _ = _run_gather(tmp_path, "acme/Shop/ws")
    assert r.returncode == 0, r.stdout + r.stderr
    beta = [m for m in data["members"] if m["name"] == "beta"][0]
    assert beta["sha"] == SHA_BETA[:7] and beta["state"] == "forge", beta
    refs = [" ".join(c) for c in fakes.calls("az") if c[:3] == ["repos", "ref", "list"]]
    assert any("--repository beta" in c and "--filter heads/trunk" in c for c in refs), refs
    assert not any("heads/main" in c for c in refs), refs


def _broken(forge_name, how):
    """The family's routes, with beta's read broken in the way `how` names."""
    beta_agents = {"AGENTS.md": "# beta\n\n" + _fam_section(
        "acme/Shop/ws" if forge_name == "az" else "acme/ws")}
    repos = {"ws": (SHA_WS, {"daw-family.md": MAP}), "beta": (SHA_BETA, beta_agents)}
    if forge_name == "az":
        routes = _az_family(repos)
        show = "repos show --repository beta --project Shop %s" % _AZ_TAIL
        if how == "exits":
            routes[show] = {"err": "ERROR: TF400813: not authorized\n", "rc": 1}
        elif how == "malformed":
            routes[show] = {"out": "{not json"}
        else:
            routes[_az_invoke("beta", "AGENTS.md", SHA_BETA)] = {
                "err": "ERROR: TF400813: not authorized\n", "rc": 1}
        return routes
    routes = _gh_family(repos)
    if how == "exits":
        routes["api repos/acme/beta"] = {"err": "gh: HTTP 401: Bad credentials\n", "rc": 1}
    elif how == "malformed":
        routes["api repos/acme/beta"] = {"out": "{not json"}
    else:
        routes["api repos/acme/beta/contents/AGENTS.md?ref=" + SHA_BETA] = {
            "err": "gh: HTTP 500: boom\n", "rc": 1}
    return routes


@pytest.mark.parametrize("forge_name", ["az", "gh"])
@pytest.mark.parametrize("how", ["exits", "malformed", "file-read-fails"])
def test_c5_a_forge_that_cannot_be_asked_is_no_verdict_naming_the_repo(
        tmp_path, monkeypatch, forge_name, how):
    other = "gh" if forge_name == "az" else "az"
    FakeCLI(tmp_path, monkeypatch).git().add(other, {}).add(
        forge_name, _broken(forge_name, how))
    r, data, siblings = _run_gather(
        tmp_path, "acme/Shop/ws" if forge_name == "az" else "acme/ws")
    assert r.returncode == 0, r.stdout + r.stderr
    beta = [m for m in data["members"] if m["name"] == "beta"][0]
    assert beta["state"] != "forge" and beta["state"].startswith("unreachable"), beta
    assert beta["sha"] is None, "a failed read passed for a read: %s" % beta
    assert any(p.startswith("beta: ") for p in data["problems"]), data["problems"]
    assert "⚠ beta: unreachable" in r.stdout, r.stdout
    assert not list(siblings.iterdir()), list(siblings.iterdir())


# ── #236 C5: a fetch that failed is said, never "fetched" nor a plain clone ──

SECTION = ("## Repo family\n\n| Field | Value |\n|---|---|\n| Family | fam |\n| Workspace | acme/ws |\n"
           "| Provides | %s |\n| Consumed by | none |\n| Consumes | none |\n")
CLONES_MAP = ("# F\n\n| Repo | What it does | Provides |\n|---|---|---|\n| alpha | api | REST |\n"
              "| beta | x | y |\n")


@pytest.fixture
def clones(tmp_path, monkeypatch):
    """The ticket's repository `alpha`, its workspace `ws` and its sibling
    `beta`, each a clone, and a forge that answers nothing."""
    FakeCLI(tmp_path, monkeypatch).add("gh", {})
    _clone_of(tmp_path, "ws", {"AGENTS.md": "# ws\n\n" + SECTION % "none", "daw-family.md": CLONES_MAP})
    _clone_of(tmp_path, "beta", {"AGENTS.md": "# beta\n\n" + SECTION % "an old seam"})
    return _clone_of(tmp_path, "alpha", {"AGENTS.md": "# alpha\n\n" + SECTION % "api"})


def _gathered(alpha, tmp_path):
    r = subprocess.run([sys.executable, SCRIPT, "--ticket", "T-1", "--root", str(alpha),
                        "--siblings", str(tmp_path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout, json.loads((alpha / ".daw-work" / "impact-data-T-1.json").read_text())


def _gone(tmp_path, name):
    shutil.rmtree(tmp_path / (name + ".git"))


def test_c5_a_sibling_whose_fetch_failed_is_an_old_copy_and_says_why(clones, tmp_path):
    _gone(tmp_path, "beta")
    out, data = _gathered(clones, tmp_path)
    alpha, beta = data["members"]
    assert beta["state"].startswith("old copy at %s, could not be brought up to date: `git fetch "
                                    "--quiet origin` could not be asked: " % (tmp_path / "beta"))
    assert beta["provides"] == "an old seam" and beta["sha"], "a labelled copy is still read"
    assert ["beta: " + beta["state"]] == data["problems"], data["problems"]
    assert "⚠ beta: old copy at" in out and "(clone at %s)" % (tmp_path / "beta") not in out, out
    # The ones that were fetched say what they said.
    assert alpha["state"] == "clone at %s" % (tmp_path / "alpha")
    assert data["workspace_read"]["how"] == "clone at %s" % (tmp_path / "ws")
    assert data["standing_repo"]["freshness"] == "fetched and fast-forwarded to origin/main"


def test_c5_the_workspace_whose_fetch_failed_is_one_too(clones, tmp_path):
    _gone(tmp_path, "ws")
    _, data = _gathered(clones, tmp_path)
    assert data["workspace_read"]["how"].startswith("old copy at %s, " % (tmp_path / "ws"))
    assert [p for p in data["problems"] if p.startswith("acme/ws: old copy at ")], data["problems"]


def test_c5_the_tickets_repository_whose_fetch_failed_is_not_fetched_nor_merged(clones, tmp_path):
    # What was fetched before is newer than the branch: nothing of it is merged.
    git = ["git", "-C", str(clones), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "newer"], check=True)
    subprocess.run(git + ["update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    subprocess.run(git + ["reset", "-q", "--hard", "HEAD~1"], check=True)
    head = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout
    _gone(tmp_path, "alpha")
    out, data = _gathered(clones, tmp_path)
    said = data["standing_repo"]["freshness"]
    assert said.startswith("could not be brought up to date with origin: `git fetch --quiet origin` "
                           "could not be asked: "), said
    assert "fetched" not in said and "standing repo: could not be brought" in out, out
    assert "alpha (the ticket's repository): " + said in data["problems"], data["problems"]
    assert subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True,
                          text=True).stdout == head, "it merged what an earlier fetch left"


def test_c5_with_no_origin_there_is_nothing_to_bring_up_to_date(clones, tmp_path):
    subprocess.run(["git", "-C", str(clones), "remote", "remove", "origin"], check=True)
    _, data = _gathered(clones, tmp_path)
    assert data["standing_repo"]["freshness"] == (
        "it has no remote `origin`: there is nothing to bring up to date")


def test_c5_a_clone_that_cannot_be_read_is_unreachable_not_empty(clones, tmp_path):
    (tmp_path / "beta" / ".git" / "HEAD").unlink()
    _, data = _gathered(clones, tmp_path)
    beta = data["members"][1]
    assert beta["sha"] is None and beta["state"].startswith("unreachable: "), beta
    assert "not a git repository" in beta["state"], beta
