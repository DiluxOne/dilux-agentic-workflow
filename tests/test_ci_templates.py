"""#105 C8: the CI templates a target repository copies to make `daw verify` a check.

`daw/ci/github-actions.yml` and `daw/ci/azure-pipelines.yml` (installed as
`.daw/ci/`) check the pull request out with its full history and run
`daw verify` on its branch. Read as data here, never run: no real CI.

What each must hold: it parses; it calls `daw verify` with the branch; the
only credential it uses is the platform's own token (`github.token`,
`System.AccessToken`), read-only, never a secret of the repository; and the
branch name, which the pull request's author chooses, reaches the script
through the environment, never interpolated into it.
"""
import os
import re

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CI = os.path.join(ROOT, "daw", "ci")
GITHUB = os.path.join(CI, "github-actions.yml")
AZURE = os.path.join(CI, "azure-pipelines.yml")
COMMAND = 'python3 .daw/scripts/daw.py verify --branch "$BRANCH"'


def _read(path):
    assert os.path.isfile(path), "%s is missing" % os.path.relpath(path, ROOT)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return text, yaml.safe_load(text)


def _steps_github(data):
    jobs = data.get("jobs") or {}
    assert len(jobs) == 1, jobs
    return next(iter(jobs.values()))["steps"]


def test_c8_the_github_workflow_parses_and_runs_daw_verify_on_the_pull_request():
    text, data = _read(GITHUB)
    on = data.get("on", data.get(True))          # YAML 1.1 reads a bare `on` as true
    assert "pull_request" in (on if isinstance(on, (dict, list)) else [on]), on
    steps = _steps_github(data)
    checkout = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    assert len(checkout) == 1, steps
    assert re.match(r"^actions/checkout@[0-9a-f]{40}$", checkout[0]["uses"]), \
        "checkout is not pinned to a full commit SHA: " + checkout[0]["uses"]
    assert checkout[0].get("with", {}).get("fetch-depth") == 0, checkout[0]
    runs = [s for s in steps if "run" in s]
    verify = [s for s in runs if COMMAND in s["run"]]
    assert len(verify) == 1, [s.get("run") for s in runs]
    env = verify[0].get("env") or {}
    assert env.get("BRANCH") == "${{ github.head_ref }}", env
    assert env.get("GH_TOKEN") == "${{ github.token }}", env


def test_c8_the_github_workflow_uses_only_the_platform_token_read_only():
    text, data = _read(GITHUB)
    assert data.get("permissions") == {"contents": "read", "pull-requests": "read"}, \
        data.get("permissions")
    for job in data["jobs"].values():
        assert "permissions" not in job or job["permissions"] == data["permissions"], job
    assert "secrets." not in text, "the workflow reads a repository secret"
    expressions = set(re.findall(r"\$\{\{\s*([^}]*?)\s*\}\}", text))
    assert expressions <= {"github.token", "github.head_ref"}, expressions
    # Nothing the pull request's author writes is interpolated into a script.
    for step in _steps_github(data):
        assert "${{" not in step.get("run", ""), step["run"]
    for event in ("pull_request_target", "workflow_run"):
        assert event not in text, "%s runs with the base's secrets on a fork's code" % event


def test_c8_the_azure_pipeline_parses_and_runs_daw_verify_on_the_pull_request():
    text, data = _read(AZURE)
    steps = data.get("steps") or []
    checkout = [s for s in steps if "checkout" in s]
    assert len(checkout) == 1 and checkout[0]["checkout"] == "self", steps
    assert checkout[0].get("fetchDepth") == 0, checkout[0]
    scripts = [s for s in steps if "script" in s or "bash" in s]
    verify = [s for s in scripts if COMMAND in (s.get("script") or s.get("bash"))]
    assert len(verify) == 1, scripts
    body = verify[0].get("script") or verify[0].get("bash")
    env = verify[0].get("env") or {}
    assert env.get("SOURCE_BRANCH") == "$(System.PullRequest.SourceBranch)", env
    assert 'BRANCH="${SOURCE_BRANCH#refs/heads/}"' in body, body
    assert env.get("AZURE_DEVOPS_EXT_PAT") == "$(System.AccessToken)", env


def test_c8_the_azure_pipeline_uses_only_the_platform_token():
    text, data = _read(AZURE)
    macros = set(re.findall(r"\$\(([^)]+)\)", text))
    assert macros <= {"System.AccessToken", "System.PullRequest.SourceBranch"}, macros
    assert "${{" not in text and "$[" not in text, "a template or runtime expression"
    for step in data.get("steps") or []:
        body = step.get("script") or step.get("bash") or ""
        assert "$(" not in body, "a pipeline macro interpolated into the script: " + body
    assert "variables" not in data and "group" not in text, "a variable group carries secrets"


def test_c8_the_templates_ship_with_the_method():
    """`daw/` installs as `.daw/`, so the templates land in `.daw/ci/` and the
    command they run is the installed `daw.py`."""
    assert os.path.isfile(os.path.join(ROOT, "daw", "scripts", "daw.py"))
    for path in (GITHUB, AZURE):
        assert ".daw/scripts/daw.py verify" in _read(path)[0]
