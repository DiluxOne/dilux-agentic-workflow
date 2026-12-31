#!/usr/bin/env python3
"""Coverage measured from the report the project's own command writes (#155).

Until #155 every coverage number DAW judged was the model's report of its run.
`tests.coverage` in `.daw/config.yml`, beside `tests.local`, names the report
`tests.local.command` writes and its format (`lcov` or `cobertura`), and this
module reads it:

- **At green** (`record`, called by `daw test green <block>` after the whole
  suite passed): the report has to have been written by that run (its mtime is
  not older than the run's start). It records, in the witnessed receipt
  `test-coverage.json`, the report's sha256, the sha256 of every file the report
  measures, the totals (line, branch, function; a figure the format does not
  carry is None, never 0 or 100), the lines the change adds or changes against
  its merge base with the default branch, covered or not, and the merge base's
  own total line coverage, measured once per merge base by running the same
  command in a temporary worktree (`test-coverage-base.json`).
- **At VERIFY** (`verify_findings`, F-VER-08): a receipt no DAW run wrote, or
  one whose measured files changed since, is **not measured**, never 0% or
  100%; the changed lines must reach `tests.coverage.floor` (90 when unset);
  the total may not go down against the merge base; and the floor may not be
  lowered against the merge base's `.daw/config.yml`. With no `tests.coverage`
  it says that coverage is the model's report, not measured.
- `measured` gives F-VER-03 and F-TEST-04 the measured totals, which win over
  the model's.

Reading (`settings`, `read_report`, `measured`, `verify_findings`) never runs
anything. Only `record`, from `daw test green`, runs the command, at the merge
base, as #114's argument list with no shell, and removes its worktree in a
`finally`. No network, only the standard library. A report path that is
absolute, holds `..`, leaves the repository or is a symlink is refused, and so
is any `<!DOCTYPE`/`<!ENTITY` in an XML report and a report over 64 MB. The
receipts keep paths, line numbers and numbers, never a file's contents.
"""
import os
import re
import shutil
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import ask  # noqa: E402  (the one place that starts git and the forges, #236)

import daw_config  # noqa: E402 — the one reader of the settings
import daw_receipt  # noqa: E402 — the one receipt writer
import daw_tests  # noqa: E402 — #114's runs, receipts and digests

FORMATS = ("lcov", "cobertura")
DEFAULT_FLOOR = 90
MAX_BYTES = 64 * 1024 * 1024
RECEIPT = "test-coverage.json"
BASE_RECEIPT = "test-coverage-base.json"
METRICS = ("line", "branch", "function")
# What a format carries: Cobertura has no figure for functions.
CARRIES = {"lcov": METRICS, "cobertura": ("line", "branch")}
# A filesystem whose times are rounded (FAT, some network mounts) writes an
# mtime up to a second before the moment it was written.
MTIME_SLACK_S = 1.0


class NotMeasured(Exception):
    """Why a report gives no number: said as that, never as 0% or 100%."""


# ── Settings ─────────────────────────────────────────────────────────────────

def settings(root):
    """`tests.coverage` of the effective config, with `floor` defaulted to 90,
    or None when `report` or `format` is not set. Raises `daw_config.Invalid`."""
    data = daw_config.load(root) or {}
    return _coverage_of(data)


def _coverage_of(data):
    cov = ((data or {}).get("tests") or {}).get("coverage") or {}
    if not isinstance(cov.get("report"), str) or not cov["report"].strip() \
            or cov.get("format") not in FORMATS:
        return None
    floor = cov.get("floor")
    return {"report": cov["report"].strip(), "format": cov["format"],
            "floor": int(floor) if isinstance(floor, int) else DEFAULT_FLOOR}


# ── Reading a report ─────────────────────────────────────────────────────────

def report_path(root, rel):
    """The report's absolute path, or NotMeasured when it is absolute, holds
    `..`, resolves outside `root` or is reached through a symlink."""
    rel = (rel or "").replace("\\", "/")
    if not rel or os.path.isabs(rel) or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel):
        raise NotMeasured("the report path `%s` is not relative to the repository" % rel)
    if ".." in rel.split("/"):
        raise NotMeasured("the report path `%s` holds `..`" % rel)
    root = os.path.abspath(root)
    path = os.path.join(root, *[p for p in rel.split("/") if p])
    walk = root
    for part in [p for p in rel.split("/") if p]:
        walk = os.path.join(walk, part)
        if os.path.islink(walk):
            raise NotMeasured("the report path `%s` is reached through a symlink" % rel)
    if os.path.commonpath([os.path.realpath(path), os.path.realpath(root)]) \
            != os.path.realpath(root):
        raise NotMeasured("the report path `%s` is outside the repository" % rel)
    return path


def _read_bytes(path, rel):
    try:
        size = os.path.getsize(path)
    except OSError:
        raise NotMeasured("the report `%s` is missing" % rel)
    if size > MAX_BYTES:
        raise NotMeasured("the report `%s` is over %d MB" % (rel, MAX_BYTES // (1024 * 1024)))
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise NotMeasured("the report `%s` cannot be read (%s)" % (rel, exc.strerror or exc))
    if not data.strip():
        raise NotMeasured("the report `%s` is empty" % rel)
    return data


def _in_repo(root, name, sources=()):
    """The repository-relative path a report names, or None when it is outside
    the repository: an absolute path relative to `root`, a relative one to each
    of `sources` (Cobertura's `<source>`) and then to `root`."""
    name = (name or "").strip().replace("\\", "/")
    if not name:
        return None
    root = os.path.realpath(root)
    tries = []
    if os.path.isabs(name):
        tries.append(name)
    else:
        for src in sources:
            src = (src or "").strip()
            if src:
                tries.append(os.path.join(src if os.path.isabs(src) else os.path.join(root, src),
                                          name))
        tries.append(os.path.join(root, name))
    for cand in tries:
        full = os.path.realpath(cand)
        if os.path.commonpath([full, root]) == root and full != root:
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if os.path.exists(full) or cand is tries[-1]:
                return rel
    return None


def _pct(hit, found):
    return None if not found else round(100.0 * hit / found, 2)


def _result(files, branch, function):
    """The parsed report: per file `{line: hits}`, and the totals."""
    found = sum(len(v) for v in files.values())
    hit = sum(1 for v in files.values() for h in v.values() if h > 0)
    if not found:
        raise NotMeasured("the report lists no line of the repository that can be covered")
    totals = {"line": _pct(hit, found),
              "branch": None if branch is None else _pct(branch[0], branch[1]),
              "function": None if function is None else _pct(function[0], function[1])}
    counts = {"line": [hit, found],
              "branch": None if branch is None else list(branch),
              "function": None if function is None else list(function)}
    return {"files": files, "totals": totals, "counts": counts}


def parse_lcov(text, root):
    files, br, fn = {}, [0, 0], [0, 0]
    cur, cur_fn = None, {}
    seen_fn = seen_br = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, _, val = line.partition(":")
        if key == "SF":
            cur = _in_repo(root, val)
            cur_fn = {}
            if cur is not None:
                files.setdefault(cur, {})
        elif key == "end_of_record":
            if cur is not None:
                fn[0] += sum(1 for h in cur_fn.values() if h > 0)
                fn[1] += len(cur_fn)
            cur, cur_fn = None, {}
        elif key == "DA":
            parts = val.split(",")
            if len(parts) < 2 or not parts[0].strip().isdigit():
                raise NotMeasured("malformed LCOV line `%s`" % line[:80])
            try:
                hits = int(float(parts[1]))
            except ValueError:
                raise NotMeasured("malformed LCOV line `%s`" % line[:80])
            if cur is not None:
                n = int(parts[0])
                files[cur][n] = max(files[cur].get(n, 0), hits)
        elif key == "BRDA":
            parts = val.split(",")
            if len(parts) != 4:
                raise NotMeasured("malformed LCOV line `%s`" % line[:80])
            seen_br = True
            if cur is not None:
                br[1] += 1
                taken = parts[3].strip()
                br[0] += 1 if taken not in ("-", "0", "") else 0
        elif key == "FN":
            seen_fn = True
            parts = val.split(",", 1)
            if cur is not None and len(parts) == 2:
                cur_fn.setdefault(parts[1].strip(), 0)
        elif key == "FNDA":
            seen_fn = True
            parts = val.split(",", 1)
            if len(parts) != 2:
                raise NotMeasured("malformed LCOV line `%s`" % line[:80])
            try:
                hits = int(float(parts[0]))
            except ValueError:
                raise NotMeasured("malformed LCOV line `%s`" % line[:80])
            if cur is not None:
                name = parts[1].strip()
                cur_fn[name] = max(cur_fn.get(name, 0), hits)
        elif key in ("TN", "LH", "LF", "BRF", "BRH", "FNF", "FNH", "VER"):
            continue
        elif key and not re.match(r"^[A-Z]+$", key):
            raise NotMeasured("malformed LCOV line `%s`" % line[:80])
    if not files and "SF:" not in text:
        raise NotMeasured("the report is not LCOV: no `SF:` record")
    return _result(files, tuple(br) if seen_br else None, tuple(fn) if seen_fn else None)


_CONDITION = re.compile(r"\((\d+)\s*/\s*(\d+)\)")


def parse_cobertura(data, root):
    lowered = data.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise NotMeasured("the Cobertura report holds a DOCTYPE or an ENTITY, which is refused")
    try:
        tree = ET.fromstring(data)
    except ET.ParseError as exc:
        raise NotMeasured("the Cobertura report is malformed XML (%s)" % exc)
    if tree.tag != "coverage":
        raise NotMeasured("the report is not Cobertura: its root is <%s>" % tree.tag)
    sources = [s.text or "" for s in tree.iter("source")]
    files, br = {}, [0, 0]
    seen_br = False
    for cls in tree.iter("class"):
        rel = _in_repo(root, cls.get("filename"), sources)
        if rel is None:
            continue
        lines = files.setdefault(rel, {})
        holder = cls.find("lines")
        for ln in (holder if holder is not None else []):
            if ln.tag != "line":
                continue
            try:
                n, hits = int(ln.get("number")), int(float(ln.get("hits")))
            except (TypeError, ValueError):
                raise NotMeasured("the Cobertura report has a <line> with no number or hits")
            lines[n] = max(lines.get(n, 0), hits)
            if (ln.get("branch") or "").lower() == "true":
                m = _CONDITION.search(ln.get("condition-coverage") or "")
                if m:
                    seen_br = True
                    br[0] += int(m.group(1))
                    br[1] += int(m.group(2))
    return _result(files, tuple(br) if seen_br else None, None)


def read_report(root, cov):
    """`(result, sha256)` of the report `cov` names, under `root`; raises
    NotMeasured with the reason."""
    if cov.get("format") not in FORMATS:
        raise NotMeasured("the report's format `%s` is not one DAW reads (%s)"
                          % (cov.get("format"), ", ".join(FORMATS)))
    path = report_path(root, cov["report"])
    data = _read_bytes(path, cov["report"])
    if cov["format"] == "lcov":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise NotMeasured("the LCOV report is not UTF-8 text")
        got = parse_lcov(text, root)
    else:
        got = parse_cobertura(data, root)
    return got, daw_tests._sha(data)


# ── The change against its merge base ────────────────────────────────────────

def merge_base(root):
    """`(sha, against)`: the merge base of HEAD with `origin/<default>` (the
    default branch from `origin/HEAD`, as the workspace resolves it), else with
    the local `main` or `master`; `(None, why)` when there is none. Raises
    `ask.CouldNotAsk` when git cannot say: that is not a branch with no base."""
    import daw_workspace  # the one resolution of the default branch
    branch = daw_workspace._default_branch(root)
    cands = (["origin/%s" % branch] if branch else []) + ["main", "master"]
    here = ask.head(root)
    for ref in cands if here else []:
        at = ask.commit(root, "refs/%s/%s" % ("remotes" if "/" in ref else "heads", ref))
        if at is None:
            continue
        sha = ask.git(root, "merge-base", here, at, no=(1,)).line
        if re.match(r"^[0-9a-f]{40}$", sha):
            return sha, ref
    return None, "no merge base with the default branch (no `origin/HEAD`, `main` or `master`)"


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_lines(root, base):
    """`{path: {line, ...}}` the working tree adds or changes against `base`
    (`git diff -U0 --no-renames`), plus every line of an untracked file."""
    try:
        out = ask.git(root, "-c", "core.quotePath=false", "diff", "-U0", "--no-renames",
                      "--no-color", "--no-ext-diff", "--no-textconv", base, "--").out
        new = ask.git(root, "ls-files", "--others", "--exclude-standard", "-z").out
    except ask.CouldNotAsk as why:
        raise NotMeasured("what the change touches against the merge base %s is not known: %s"
                          % (base[:12], why))
    lines, cur = {}, None
    for row in out.splitlines():
        if row.startswith("+++ "):
            path = row[4:]
            cur = path[2:] if path.startswith("b/") else None
            continue
        m = _HUNK.match(row)
        if m and cur:
            start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            lines.setdefault(cur, set()).update(range(start, start + count))
    for rel in new.split("\0"):
        if not rel:
            continue
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                n = fh.read().count(b"\n") + 1
        except OSError:
            continue
        lines.setdefault(rel, set()).update(range(1, n + 1))
    return lines


def _ranges(nums):
    out, nums = [], sorted(nums)
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else "%d-%d" % (nums[i], nums[j]))
        i = j + 1
    return out


def change_result(report, changed):
    """The change's covered and uncovered lines, counted only where the report
    lists the line as coverable."""
    covered, uncovered = 0, {}
    for rel, nums in sorted(changed.items()):
        listed = report["files"].get(rel)
        if not listed:
            continue
        for n in sorted(nums):
            if n not in listed:
                continue
            if listed[n] > 0:
                covered += 1
            else:
                uncovered.setdefault(rel, []).append(n)
    missed = sum(len(v) for v in uncovered.values())
    return {"covered": covered, "coverable": covered + missed,
            "pct": _pct(covered, covered + missed),
            "uncovered": {rel: _ranges(v) for rel, v in uncovered.items()}}


# ── The merge base's own run ─────────────────────────────────────────────────

def measure_base(root, ticket, local, cov, base):
    """The merge base's total line coverage, `{sha, line}` or `{sha,
    not_measured}`: cached per merge base in `test-coverage-base.json`, else
    measured by running the command in a temporary worktree at `base`, which is
    always removed. Raises `NotMeasured` when git cannot make the worktree: that
    says nothing of the merge base, so it is never cached."""
    if base is None:
        return {"sha": None, "not_measured": "there is no merge base"}
    cached = daw_tests.read_named(root, ticket, BASE_RECEIPT)
    if cached and cached.get("sha") == base and cached.get("command") == local["command"] \
            and cached.get("report_path") == cov["report"]:
        return {k: cached.get(k) for k in ("sha", "line", "not_measured") if k in cached}
    got = {"sha": base}
    tmp = tempfile.mkdtemp(prefix="daw-coverage-base-")
    tree = os.path.join(tmp, "base")
    try:
        made = ask.git(root, "worktree", "add", "--detach", "--quiet", tree, base, act=True,
                       timeout=300)
        if not made.asked:
            raise NotMeasured("the merge base %s could not be checked out: %s"
                              % (base[:12], made.failure))
        else:
            started = time.time()
            ran = daw_tests.run(tree, local)
            if "skipped" in ran:
                got["not_measured"] = ran["skipped"]
            elif ran.get("exit_code") != 0:
                got["not_measured"] = ("the command failed at the merge base (%s)"
                                       % ("timed out" if ran.get("timeout")
                                          else "exit %s" % ran.get("exit_code")))
            else:
                try:
                    _fresh(report_path(tree, cov["report"]), cov["report"], started)
                    report, _ = read_report(tree, cov)
                    got["line"] = report["totals"]["line"]
                except NotMeasured as why:
                    got["not_measured"] = str(why)
    finally:
        _drop_worktree(root, tree, tmp)
    body = dict(got, command=local["command"], report_path=cov["report"],
                at=daw_receipt.now_iso())
    daw_tests.write_receipt(root, ticket, BASE_RECEIPT, body)
    return got


def _drop_worktree(root, tree, tmp):
    """The temporary worktree gone, whatever git says: the folder goes, and
    `prune` makes git forget it. Said when it does not."""
    ask.git(root, "worktree", "remove", "--force", tree, act=True, timeout=120)
    shutil.rmtree(tmp, ignore_errors=True)
    pruned = ask.git(root, "worktree", "prune", act=True)
    if not pruned.asked:
        ask.notice("the merge base's worktree is gone and git still lists it", pruned.failure)


def _fresh(path, rel, started):
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        raise NotMeasured("the report `%s` is missing: the command did not write it" % rel)
    if mtime + MTIME_SLACK_S < started:
        raise NotMeasured("the report `%s` was not written by this run (it is older than the "
                          "run's start)" % rel)


# ── Recording, at green ──────────────────────────────────────────────────────

def record(root, ticket, local, cov, started):
    """Read the report the whole suite's run (started at `started`, a
    `time.time()`) wrote, and write the witnessed receipt `test-coverage.json`.
    Returns a line for the person."""
    body = {"format": cov["format"], "floor": cov["floor"], "at": daw_receipt.now_iso(),
            "report": {"path": cov["report"]}}
    try:
        _fresh(report_path(root, cov["report"]), cov["report"], started)
        report, sha = read_report(root, cov)
        base, against = merge_base(root)
        change = change_result(report, changed_lines(root, base)) if base else None
        before = measure_base(root, ticket, local, cov, base) if base else None
    except (NotMeasured, ask.CouldNotAsk) as why:
        body.update(result="not-measured", reason=str(why))
        daw_tests.write_receipt(root, ticket, RECEIPT, body)
        return "coverage NOT measured: %s" % why
    if base is None:
        body.update(result="not-measured", reason=against)
        daw_tests.write_receipt(root, ticket, RECEIPT, body)
        return "coverage NOT measured: %s" % against
    body["report"]["sha256"] = sha
    body.update(result="measured", totals=report["totals"], counts=report["counts"],
                unreported=[m for m in METRICS if m not in CARRIES[cov["format"]]],
                files={rel: daw_tests.file_digest(root, rel) for rel in sorted(report["files"])},
                change=dict(change, base=base, against=against),
                base=before)
    daw_tests.write_receipt(root, ticket, RECEIPT, body)
    return "coverage measured: %s" % _numbers(body)


def _numbers(body):
    t, ch = body["totals"], body["change"]
    parts = []
    if ch["coverable"]:
        parts.append("the change's lines %s%% (%d/%d)" % (_fmt(ch["pct"]), ch["covered"],
                                                          ch["coverable"]))
    else:
        parts.append("the change adds or changes no line that can be covered")
    parts.append("total line %s%%" % _fmt(t["line"]))
    for m in ("branch", "function"):
        if m in body.get("unreported", []):
            parts.append("%s not measured (%s does not report it)" % (m, body["format"]))
        elif t.get(m) is None:
            parts.append("%s not measured (the report lists none)" % m)
        else:
            parts.append("%s %s%%" % (m, _fmt(t[m])))
    return ", ".join(parts)


def _fmt(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


# ── Reading the receipt: F-VER-03, F-TEST-04 and F-VER-08 ────────────────────

def _judged(root, ticket):
    """`(cov, receipt, why)`: the setting, the receipt when it is measured and
    still true of the files it measured, else why not (a reason, never a
    number). `cov` None is no setting."""
    cov = settings(root)
    if cov is None:
        return None, None, None
    got = daw_tests.read_named(root, ticket, RECEIPT) if ticket else None
    if got is None:
        return cov, None, ("no coverage receipt a DAW run wrote: run `python3 .daw/scripts/"
                           "daw.py test green <block>`")
    if got.get("result") != "measured":
        return cov, None, got.get("reason") or "the last green run measured nothing"
    files = got.get("files") if isinstance(got.get("files"), dict) else {}
    changed = [rel for rel in sorted(files) if daw_tests.file_digest(root, rel) != files[rel]]
    if changed:
        return cov, None, ("the report measured files that changed since: `%s`; run `daw test "
                           "green` again" % "`, `".join(changed[:5]))
    return cov, got, None


def measured(root, ticket):
    """The measured totals for F-VER-03 and F-TEST-04, `{line, branch,
    function, format, unreported}` (a figure the format does not carry is
    None), or None when coverage is not set or not measured. Only reads."""
    try:
        cov, got, _ = _judged(os.path.abspath(root), ticket)
    except daw_config.Invalid:
        return None
    if got is None:
        return None
    t = got.get("totals") or {}
    return {"line": t.get("line"), "branch": t.get("branch"), "function": t.get("function"),
            "format": got.get("format"), "unreported": list(got.get("unreported") or [])}


def base_floor(root, base):
    """`tests.coverage.floor` in the merge base's `.daw/config.yml`, or None
    when it sets none."""
    if not base:
        return None
    text = ask.file_at(root, base, daw_config.CONFIG.replace(os.sep, "/"))
    if text is None:
        return None
    try:
        cov = _coverage_of(daw_config.read_text(text, "the merge base's " + daw_config.CONFIG))
    except daw_config.Invalid:
        return None
    return cov["floor"] if cov else None


def verify_findings(root, ticket):
    """F-VER-08's findings, `[(level, message)]` with level `fail`, `warn` or
    `ok`. Only reads."""
    root = os.path.abspath(root)
    try:
        cov, got, why = _judged(root, ticket)
    except daw_config.Invalid as exc:
        return [("fail", "%s cannot be read (%s), so coverage cannot be judged"
                 % (daw_config.CONFIG, exc))]
    if cov is None:
        return [("warn", "`tests.coverage` is not set: coverage is the model's report, not "
                         "measured")]
    if got is None:
        return [("fail", "coverage not measured: %s" % why)]
    out = []
    floor = cov["floor"]
    change = got.get("change") or {}
    try:
        before = base_floor(root, change.get("base"))
    except ask.CouldNotAsk as why:
        return [("fail", "the floor at the merge base is not known, so whether this change lowers "
                         "it is not either: %s" % why)]
    if before is not None and floor < before:
        out.append(("fail", "`tests.coverage.floor` is %d%% here and %d%% at the merge base: a "
                            "change may not lower its own floor" % (floor, before)))
    if change.get("coverable"):
        pct = change.get("pct") or 0.0
        if pct < floor:
            where = "; ".join("%s: %s" % (rel, ", ".join(r)) for rel, r in
                              sorted((change.get("uncovered") or {}).items()))
            out.append(("fail", "the lines the change adds or changes are covered %s%% (%d/%d), "
                                "under the floor of %d%%. Not covered: %s"
                        % (_fmt(pct), change["covered"], change["coverable"], floor, where)))
    base = got.get("base") or {}
    total = (got.get("totals") or {}).get("line")
    if base.get("line") is not None and total is not None and total < base["line"]:
        out.append(("fail", "total line coverage goes down against the merge base %s: %s%% "
                            "there, %s%% now" % ((base.get("sha") or "")[:12],
                                                  _fmt(base["line"]), _fmt(total))))
    elif base.get("line") is None:
        out.append(("warn", "the merge base was not measured (%s): only the floor on the change "
                            "is judged" % (base.get("not_measured") or "no run")))
    if not any(level == "fail" for level, _ in out):
        out.append(("ok", "measured from `%s` (%s): %s, floor %d%%%s" % (
            got["report"]["path"], got["format"], _numbers(got), floor,
            "" if base.get("line") is None else ", the merge base's total %s%%"
            % _fmt(base["line"]))))
    return out
