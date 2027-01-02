#!/usr/bin/env python3
"""DAW — the impact analysis's deterministic half.

Standing in ANY repo of a family, classification's first duty is the impact
question: which members does this work hit, and which does it provably not.
The MODEL owns the verdict; this script owns everything a script can own —
so the verdict is written over fresh, complete, recorded facts instead of
memory and goodwill:

  gather (default)   Resolve the family from this repo's `## Repo family`,
                     then READ every member at its default branch — the map
                     (daw-family.md) and each member's seams — straight from
                     the forge, no clone: looking at a repository is not a
                     reason to put it on disk, and at family-of-a-thousand
                     scale it is not affordable either. A sibling clone is
                     the offline fallback, never the first choice, and
                     nothing is ever cloned. Each member records the SHA it
                     was read at AND how it was read, so the receipt can say
                     which repos came from the forge and which from a disk
                     that may be behind. The facts land in
                     `.daw-work/impact-data-<ticket>.json`.

  --validate FILE    Judge the model-written verdict at FILE against the
                     gathered facts: EVERY member must appear — impacted, or
                     under "Sin impacto" with a non-empty reason — and no
                     invented repo may appear as impacted. On PASS, write the
                     content-hashed receipt the CLASSIFY→DEFINE gate demands.

The receipt's honest bargain (daw_receipt.py says it plainly): it does not
prove the judgment is right — it proves the judgment was made over the whole
family, freshly read, and that skipping the step is a deliberate act that
leaves no file where the record demands one.

Usage:
  python3 family_impact.py [--root .] [--ticket T-1] [--siblings DIR]
  python3 family_impact.py --validate .daw-work/impact-T-1.md [--root .]
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ask  # noqa: E402  (the one place that starts git and the forges, #236)
import daw_family                                             # noqa: E402
import daw_receipt                                            # noqa: E402
import daw_workspace as _workspace                            # noqa: E402
import forge                                                  # noqa: E402
import importlib.util as _ilu                                 # noqa: E402

_spec = _ilu.spec_from_file_location(
    "daw_family_catalog",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "family_catalog.py"))
_catalog = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_catalog)


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# What a report says of a clone whose fetch failed: what was read there may be
# older than the repository, and a reader has to know which claims rest on it.
OLD_COPY = "old copy at %s, could not be brought up to date: %s"
NOT_CURRENT = "could not be brought up to date with origin: %s"


def _fetch(clone):
    """None, or why origin could not be fetched: an unreachable remote is a
    FACT to record, not a crash, and never a clone that is up to date."""
    got = ask.git(clone, "fetch", "--quiet", "origin", act=True, timeout=60)
    return None if got.asked else str(got.failure)


def _default_branch(clone):
    """The remote's default branch, from origin/HEAD; 'main' as the guess of
    last resort (a fresh `gh repo clone` always sets origin/HEAD)."""
    return ask.default_branch(clone) or "main"


def _read_clone(clone, paths):
    """(sha, {path: text}) at origin/<default> — what was fetched, not whatever
    the working tree holds mid-edit. A file that is not there is `""`."""
    ref = "refs/remotes/origin/" + _default_branch(clone)
    sha = ask.commit(clone, ref)
    if sha is None:
        return None, {}
    return sha[:7], {p: ask.file_at(clone, ref, p, timeout=60) or "" for p in paths}


def _forge_read(slug, paths):
    """(short sha, {path: text}) of `slug` at the head of its own default
    branch, every file from that one commit, or (None, why).

    A file the forge says is absent is `""`; a file it cannot be asked for
    fails the whole read, never an empty file standing in for it."""
    why = []
    head = forge.head_at_default(slug, why=why)
    if head is forge.NO_VERDICT:
        return None, "; ".join(why) or "the forge named no head"
    files = {}
    for path in paths:
        got = forge.file_at_commit(slug, path, head["sha"])
        if got is forge.NO_VERDICT or got is forge.NO_COMMIT:
            return None, "the forge could not read %s at %s" % (path, head["sha"][:7])
        files[path] = got["text"] or ""
    return head["sha"][:7], files


def _read_repo(slug, siblings, paths):
    """(sha, {path: text}, how) for one repo, read at its default branch.

    The forge first (GitHub or Azure DevOps, by the slug's shape); a sibling
    clone that already exists second, fetched so it is not read stale. Never
    a clone: gather's job is to LOOK at the family, and a look that leaves a
    thousand working trees behind is a different job. A clone there that is
    another repository's (`daw_family`) is not read: it is no copy of this one.
    `how` travels into the report because "read from the forge" and "read from
    a clone on this disk" are not the same claim.
    """
    sha, files = _forge_read(slug, paths)
    if sha:
        return sha, files, "forge"
    reason = files
    dest = os.path.join(siblings, slug.rsplit("/", 1)[-1])
    try:
        if daw_family.checked(dest, slug) is None:
            return None, {}, ("unreachable: the forge did not answer (%s) and there is no "
                              "clone under %s" % (reason, siblings))
        stale = _fetch(dest)
        sha, files = _read_clone(dest, paths)
    except daw_family.Refused as why:
        return None, {}, "unreachable: the forge did not answer (%s), and %s" % (reason, why)
    except ask.CouldNotAsk as why:
        return None, {}, ("unreachable: the forge did not answer (%s) and the clone at %s "
                          "could not be read (%s)" % (reason, dest, why))
    if sha is None:
        return None, {}, ("unreachable: the forge did not answer (%s) and the clone at %s "
                          "holds nothing of an origin" % (reason, dest))
    return sha, files, OLD_COPY % (dest, stale) if stale else "clone at %s" % dest


STORE_ROWS = "docs/daw/store/renglones.md"


def _store_rows(text):
    """{repo: {sha, renglón}} from the store's managed block, or {} without one.

    The store is the workspace's file and it may simply not exist yet — a
    family that never ran the sweep gets exactly the analysis it got before,
    with `store.present` false in the facts so the absence is a recorded state
    rather than a silence.
    """
    if not text:
        return {}
    rows = _catalog._table_rows(
        _catalog._managed(text, _catalog.ROWS_BEGIN, _catalog.ROWS_END) or [])
    out = {}
    for cells in rows:
        name = cells[0].strip().rsplit("/", 1)[-1]
        if not name:
            continue
        out[name] = {"sha": (cells[1].strip() if len(cells) > 1 else ""),
                     "renglon": (cells[2].strip() if len(cells) > 2 else "")}
    return out


def _standing_repo_freshness(root):
    """The one working tree the ticket will actually change: fetch always;
    fast-forward the default branch only when it is checked out and clean.
    A diverged or dirty tree is REPORTED, never merged over — an automatic
    merge mid-run is a box of surprises nobody ordered. Nor is anything merged
    when origin could not be fetched: what is here of it may be old."""
    try:
        if ask.remote_url(root) is None:
            return "it has no remote `origin`: there is nothing to bring up to date"
        stale = _fetch(root)
        if stale:
            return NOT_CURRENT % stale
        branch = _default_branch(root)
        current = ask.branch(root)
        if current != branch:
            return "fetched; on `%s`, not `%s` — left as-is" % (current or "?", branch)
        if ask.git(root, "status", "--porcelain").line:
            return "fetched; working tree has local changes — left as-is"
        merged = ask.git(root, "merge", "--ff-only", "origin/%s" % branch, act=True)
        if merged.asked:
            return "fetched and fast-forwarded to origin/%s" % branch
        if ask.git(root, "merge-base", "--is-ancestor", "HEAD", "origin/%s" % branch,
                   no=(1,)).yes:
            return NOT_CURRENT % merged.failure
        return ("fetched; local %s DIVERGED from origin — resolve it before "
                "branching (no automatic merge)" % branch)
    except ask.CouldNotAsk as why:
        return NOT_CURRENT % why


def gather(root, ticket, siblings=None):
    """The facts: family, members, seams, freshness — everything deterministic."""
    try:
        agents = open(os.path.join(root, "AGENTS.md"), encoding="utf-8").read()
    except OSError:
        agents = ""
    section = _catalog.family_section(agents)
    if not section:
        print("family_impact: this repo declares no `## Repo family` — single-repo "
              "flow, nothing to gather.", file=sys.stderr)
        return 3

    # The one parser of the Workspace field (#100), never a regex of its own.
    try:
        ws = _workspace.declared(agents)
    except _workspace.Invalid as why:
        print("family_impact: %s — fix AGENTS.md § Repo family first." % why,
              file=sys.stderr)
        return 2
    if ws is None:
        print("family_impact: the `## Repo family` section names no Workspace — fix "
              "AGENTS.md § Repo family first.", file=sys.stderr)
        return 2
    ws_slug = ws["slug"]
    family = section.get("family", "").strip() or "?"
    siblings = os.path.abspath(siblings or os.path.dirname(os.path.abspath(root)))
    report = {"family": family, "workspace": ws_slug, "ticket": ticket,
              "generated_at": _now_iso(), "standing_repo": None,
              "members": [], "problems": []}

    report["standing_repo"] = {
        "path": os.path.abspath(root),
        "freshness": _standing_repo_freshness(root),
    }
    if report["standing_repo"]["freshness"].startswith(NOT_CURRENT % ""):
        report["problems"].append("%s (the ticket's repository): %s" % (
            os.path.basename(os.path.abspath(root)), report["standing_repo"]["freshness"]))

    ws_sha, ws_files, ws_how = _read_repo(
        ws_slug, siblings, ("daw-family.md", "familia.md", STORE_ROWS))
    if ws_sha is None:
        print("family_impact: cannot reach the workspace %s (%s) — without the "
              "map there is no family to analyse." % (ws_slug, ws_how),
              file=sys.stderr)
        return 2
    report["workspace_read"] = {"sha": ws_sha, "how": ws_how}
    if ws_how.startswith(OLD_COPY[:8]):
        report["problems"].append("%s: %s" % (ws_slug, ws_how))
    store_rows = _store_rows(ws_files.get(STORE_ROWS) or "")
    report["store"] = {"path": STORE_ROWS, "rows": len(store_rows),
                       "present": bool(store_rows)}
    familia_text = ws_files.get("daw-family.md") or ws_files.get("familia.md")
    if not familia_text:
        print("family_impact: %s has no daw-family.md at its default branch (read "
              "%s) — the map is the workspace's one job." % (ws_slug, ws_how),
              file=sys.stderr)
        return 2
    rows = _parse_familia(familia_text)
    if not rows:
        print("family_impact: the family map of %s (read %s) has no member table."
              % (ws_slug, ws_how), file=sys.stderr)
        return 2

    # The members live beside the workspace: under its owner on GitHub, in its
    # org/project on Azure DevOps. A row naming a full slug of the workspace's
    # own shape is taken as it is; any other by its last segment.
    prefix = ws_slug.rsplit("/", 1)[0]
    shape = len(ws_slug.split("/"))
    for row in rows:
        name = row["name"].rsplit("/", 1)[-1]
        slug = row["name"] if len(row["name"].split("/")) == shape \
            else "%s/%s" % (prefix, name)
        member = {"name": name, "slug": slug,
                  "provides": row.get("provides", "none"),
                  "consumed_by": row.get("consumed by", "none"),
                  "consumes": row.get("consumes", "none"),
                  "state": None, "sha": None, "renglon": None,
                  "row_sha": None, "row_behind": None}
        sha, files, how = _read_repo(slug, siblings, ("AGENTS.md",))
        member["state"] = how
        if sha is None or how.startswith(OLD_COPY[:8]):
            report["problems"].append("%s: %s" % (name, how))
        if sha is not None:
            member["sha"] = sha
            fresh_agents = files.get("AGENTS.md") or ""
            row = store_rows.get(name)
            if row:
                member["renglon"] = row["renglon"]
                member["row_sha"] = row["sha"]
                # Behind-ness is a FACT the verdict is written over, not a
                # blocker: the store may lag the repo and the analysis still
                # has to happen. What must never happen is the lag being
                # invisible, so the row travels with the two SHAs and the
                # printed line says it out loud.
                member["row_behind"] = bool(
                    row["sha"] and sha and not sha.startswith(row["sha"])
                    and not row["sha"].startswith(sha))
            fresh = _catalog.family_section(fresh_agents)
            if fresh:
                # The member's own declaration wins over the map's copy — the
                # catalog doctrine, applied here too.
                member["provides"] = fresh.get("provides", member["provides"])
                member["consumed_by"] = fresh.get("consumed by", member["consumed_by"])
                member["consumes"] = fresh.get("consumes", member["consumes"])
        report["members"].append(member)

    os.makedirs(os.path.join(root, ".daw-work"), exist_ok=True)
    out_path = os.path.join(root, ".daw-work",
                            "impact-data-%s.json" % (ticket or "unticketed"))
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)

    if not store_rows:
        print("family_impact: no store at %s in %s — the analysis runs on the "
              "declared seams alone, as it did before the store existed."
              % (STORE_ROWS, ws_slug))
    print("family_impact: family `%s` · %d member(s) read at their default "
          "branch · workspace %s via %s · data: %s"
          % (family, len(report["members"]), ws_slug, ws_how,
             os.path.relpath(out_path, root)))
    print("  standing repo: %s" % report["standing_repo"]["freshness"])
    for m in report["members"]:
        print("  · %s @ %s (%s) — provides: %s · consumed by: %s"
              % (m["name"], m["sha"] or "?", m["state"], m["provides"],
                 m["consumed_by"]))
        if m.get("renglon"):
            print("      store: %s%s" % (
                m["renglon"][:110],
                "  ⚠ row read at %s, repo now at %s" % (m["row_sha"], m["sha"])
                if m.get("row_behind") else ""))
    for p in report["problems"]:
        print("  ⚠ %s" % p)
    print("Now write the verdict to .daw-work/impact-%s.md — every member above, "
          "impacted or `Sin impacto` with its reason — and validate it with "
          "--validate." % (ticket or "unticketed"))
    return 0


def _parse_familia(text):
    """The family map's member table, standalone (same tolerance as familia_map)."""
    rows, headers = [], None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [c.lower() for c in cells]
        if headers is None:
            if any("repo" in c for c in low):
                headers = low
            continue
        if set(c.strip("-: ") for c in low) <= {""}:
            continue
        row = dict(zip(headers, cells))
        name = re.sub(r"[`*]", "", row.get(next((h for h in headers if "repo" in h), ""), "")).strip()
        if not name:
            continue

        def col(*keys):
            # Whole-word header match, same reason as familia_map's: `consume`
            # must never be satisfied by the `consumed by` column.
            for k in keys:
                for h in headers:
                    if h == k or re.search(r"(?:^|\s)%s(?:$|\s)" % re.escape(k), h):
                        return re.sub(r"[`*]", "", row.get(h, "")).strip() or "none"
            return "none"
        rows.append({"name": name,
                     "provides": col("expone", "provides", "hace", "what"),
                     "consumed by": col("consumed by", "consumen", "consumido"),
                     "consumes": col("consume")})
    return rows


def validate(root, verdict_path):
    """Judge the verdict against the gathered facts; receipt on PASS."""
    try:
        verdict = open(verdict_path, encoding="utf-8").read()
    except OSError as exc:
        print("family_impact: cannot read %s: %s" % (verdict_path, exc), file=sys.stderr)
        return 2
    m = re.search(r"impact-(.+?)\.md$", os.path.basename(verdict_path))
    ticket = m.group(1) if m else None
    data_path = os.path.join(root, ".daw-work",
                             "impact-data-%s.json" % (ticket or "unticketed"))
    try:
        data = json.load(open(data_path, encoding="utf-8"))
    except OSError:
        print("family_impact: no gathered facts at %s — run the gather step first; "
              "a verdict with no fresh facts under it is an opinion." % data_path,
              file=sys.stderr)
        return 1

    problems = []
    members = [m["name"] for m in data.get("members", [])]
    if not members:
        problems.append("the data file lists no members — regather")
    body = verdict
    # "Sin impacto" block: lines mentioning a member need a reason after a dash.
    for name in members:
        pattern = re.compile(r"^.*\b%s\b.*$" % re.escape(name), re.MULTILINE)
        hit = pattern.search(body)
        if not hit:
            problems.append("member `%s` appears nowhere — impacted or not, every "
                            "member gets a line" % name)
            continue
        line = hit.group(0)
        sin = re.search(r"sin impacto\s*[:—–-]?\s*(.*)$", line, re.IGNORECASE)
        if sin and len(sin.group(1).strip()) < 8:
            problems.append("member `%s` is 'Sin impacto' with no real reason — "
                            "an unexplained exclusion is a member nobody analysed"
                            % name)
    impacted = []
    for ln in body.splitlines():
        if not re.search(r"impact", ln, re.IGNORECASE):
            continue
        m2 = re.match(r"[ \t|*`-]{0,8}([A-Za-z0-9._\-]+)`?[ \t]*(?:\||—|:)", ln)
        if m2:
            impacted.append(m2.group(1))
    known = set(members)
    for cand in impacted:
        if cand not in known and re.match(r"^[a-z0-9][a-z0-9._\-]+$", cand) \
                and cand.count("-") >= 1 and cand not in ("sin-impacto",):
            problems.append("`%s` is named as impacted and is not in the family — "
                            "the split cannot schedule a repo the map does not know"
                            % cand)
    if not re.search(r"sin impacto", body, re.IGNORECASE) and len(members) > 1:
        # Not an error by itself — an initiative CAN hit everyone — but the
        # verdict must say so in words, not by omission.
        if not re.search(r"impacta.*tod|all members|toda la familia", body, re.IGNORECASE):
            hit_all = all(
                re.search(r"^.*\b%s\b.*$" % re.escape(n), body, re.MULTILINE)
                for n in members)
            if not hit_all:
                problems.append("no `Sin impacto` section and not every member is "
                                "listed as impacted — the family does not add up")

    if problems:
        print("family_impact --validate: FAILED")
        for p in problems:
            print("  ❌ " + p)
        return 1
    name = daw_receipt.write(verdict_path, "impact", verdict)
    print("family_impact --validate: PASSED — every member of `%s` accounted for."
          % data.get("family", "?"))
    print("Receipt: %s" % name)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--ticket", default=None)
    ap.add_argument("--siblings", default=None,
                    help="where the family's clones live (default: the parent dir)")
    ap.add_argument("--validate", default=None, metavar="IMPACT_MD")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    if args.validate:
        sys.exit(validate(root, args.validate))
    sys.exit(gather(root, args.ticket, args.siblings))


if __name__ == "__main__":
    sys.exit(ask.answered("family_impact", main))
