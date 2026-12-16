"""Issue #88: the suite's SAST fixture must be dated relative to the day it runs.

The fixture in scripts/verify_install.sh is rendered as the suite would write it,
then validated by validate_sast.py against the day the suite runs (yesterday is
the day the fixture says it was written). It must pass on any day.
"""
import datetime
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "scripts" / "verify_install.sh"
VALIDATOR = ROOT / "daw" / "scripts" / "validate_sast.py"


def render_fixture():
    """Render the heredoc that writes sast-FEAT-001.md, as the shell would."""
    lines = SUITE.read_text(encoding="utf-8").split("\n")
    start = next(i for i, l in enumerate(lines)
                 if "sast-FEAT-001.md" in l and "<<" in l and l.lstrip().startswith("cat"))
    m = re.search(r"<<-?\s*(['\"]?)(\w+)\1", lines[start])
    quoted, tag = bool(m.group(1)), m.group(2)
    end = next(i for i in range(start + 1, len(lines)) if lines[i].strip() == tag)
    body = "\n".join(lines[start + 1:end]) + "\n"
    # assignments just above the heredoc (a fixed suite may compute its dates there)
    pre = []
    i = start - 1
    while i >= 0 and lines[i].strip() and (lines[i].startswith("#") or re.match(r"[A-Za-z_]\w*=", lines[i])):
        if not lines[i].startswith("#"):
            pre.insert(0, lines[i])
        i -= 1
    if quoted and not pre:
        return body
    script = "\n".join(pre) + "\ncat <<'__END__'\n" + body + "__END__\n" if quoted else \
             "\n".join(pre) + "\ncat <<__END__\n" + body + "__END__\n"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          cwd=ROOT).stdout


def test_sast_fixture_passes_validation_on_the_day_the_suite_runs(tmp_path):
    repo = tmp_path / "repo"
    (repo / "docs/daw/security").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    report = repo / "docs/daw/security/sast-FEAT-001.md"
    report.write_text(render_fixture(), encoding="utf-8")

    yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    r = subprocess.run([sys.executable, str(VALIDATOR), str(report), "--tier", "FEATURE",
                        "--today", yesterday], capture_output=True, text=True, cwd=repo)
    assert r.returncode == 0, (
        "the SAST fixture does not pass on the day the suite runs:\n" + (r.stdout + r.stderr)[-600:])
